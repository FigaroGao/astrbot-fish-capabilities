import sqlite3
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock
from zipfile import ZipFile

import pytest

from astrbot_plugin_fish_capabilities.services.novels import NovelShelf, PART_SIZE
from astrbot_plugin_fish_capabilities.services.policy import CapabilityError


def sample_epub(path):
    with ZipFile(path, 'w') as archive:
        archive.writestr('META-INF/container.xml', '<container><rootfiles><rootfile full-path="book.opf"/></rootfiles></container>')
        archive.writestr('book.opf', '''<package><metadata><title>试读</title></metadata>
        <manifest><item id="cover" href="Cover.xhtml"/><item id="one" href="one.xhtml"/>
        <item id="two" href="two.xhtml"/></manifest>
        <spine><itemref idref="cover"/><itemref idref="one"/><itemref idref="two"/></spine></package>''')
        archive.writestr('one.xhtml', '<html><head><title>头部</title></head><body><p>正文甲</p></body></html>')
        archive.writestr('two.xhtml', '<html><body><p>正文乙</p></body></html>')


@pytest.mark.asyncio
async def test_epub_reads_one_chapter_and_keeps_only_private_progress(tmp_path):
    judge = AsyncMock(return_value={'plot': '读后摘要', 'interest': '悬念', 'keep_reading': True})
    shelf = NovelShelf(tmp_path, {}, judge, clock=lambda: 123)
    sample_epub(shelf.books / 'sample.epub')
    book = shelf.status()[0]
    assert book['chapters'] == 2
    assert (await shelf.read(book['id']))['chapter_complete']
    assert judge.await_args.args[0]['fragment'] == '正文甲'
    assert shelf.status()[0]['last_completed_chapter'] == '第 1 节'
    assert shelf.status()[0]['next_chapter'] == '第 2 节'
    assert '正文甲' not in str(shelf.status())
    assert 'reading_note' not in shelf.status()[0]
    discussion = shelf.status(include_notes=True)[0]
    assert discussion['reading_note'] == {'plot': '读后摘要', 'interest': '悬念'}
    assert '正文甲' not in str(discussion)
    with sqlite3.connect(shelf.database) as db:
        assert db.execute('SELECT chapter,at,plot,interest FROM progress').fetchone() == (1, 123, '读后摘要', '悬念')
    restored = NovelShelf(tmp_path, {}, judge)
    assert (await restored.read(book['id']))['state'] == 'finished'
    assert judge.await_args.args[0]['fragment'] == '正文乙'
    assert judge.await_args.args[0]['recent_chapters'][0]['chapter'] == '第 1 节'
    assert [n['chapter'] for n in restored.chapter_notes(book['id'])] == ['第 2 节', '第 1 节']
    assert restored.chapter_notes(book['id'], '第1节')[0]['plot'] == '读后摘要'


@pytest.mark.asyncio
async def test_long_text_resumes_at_part_and_can_stop_on_disinterest(tmp_path):
    judge = AsyncMock(side_effect=[
        {'plot': '前段', 'keep_reading': True}, {'plot': '后段', 'keep_reading': False}])
    shelf = NovelShelf(tmp_path, {}, judge)
    (shelf.books / 'sample.txt').write_text('第一章\n' + '字' * PART_SIZE + '尾\n第二章\n后续', encoding='utf-8')
    book = shelf.status()[0]['id']
    assert not (await shelf.read(book))['chapter_complete']
    assert shelf.chapter_notes(book) == []
    assert (await shelf.read(book))['state'] == 'paused'
    assert judge.await_args.args[0]['fragment'] == '尾'
    assert judge.await_args.args[0]['current_chapter_so_far'] == '前段'
    assert shelf.chapter_notes(book, '第一章')[0]['plot'] == '后段'
    assert (await shelf.read(book))['state'] == 'paused'
    assert judge.await_count == 2


@pytest.mark.asyncio
async def test_fanqie_registers_catalog_then_fetches_only_free_current_chapter(tmp_path):
    request = Mock(side_effect=[
        {'data': {'chapterListWithVolume': [[{'itemId': '12', 'needPay': 0},
                                              {'itemId': '13', 'needPay': 1}]]}},
        {'content': '<p>公开章</p>'}])
    judge = AsyncMock(return_value={'plot': '摘要', 'keep_reading': True})
    shelf = NovelShelf(tmp_path, {'novel_fanqie_enabled': True}, judge, request=request)
    assert shelf.add('123', '题目')['chapters'] == 1
    request.assert_called_once_with('catalog', book_id='123')
    await shelf.read('fanqie-123')
    request.assert_called_with('content', item_id='12')
    assert judge.await_args.args[0]['fragment'] == '公开章'


def ranked_book():
    return {'id':'101','title':'新书名','author':'同一作者','intro':'简介','latest':'最近更新','first_id':'200'}


@pytest.mark.parametrize('reason,interest,shares', [('owner','',True),('self','',False),
                                                    ('self','悬念',True),('','悬念',False)])
@pytest.mark.asyncio
async def test_novel_share_requires_specific_basis_and_keeps_recap(tmp_path,reason,interest,shares):
    judge=AsyncMock(return_value={'plot':'剧情摘要','interest':interest,'keep_reading':True,'share_reason':reason})
    shelf=NovelShelf(tmp_path,{},judge)
    sample_epub(shelf.books/'sample.epub')
    book=shelf.status()[0]['id']
    assert (await shelf.read(book))['share_worthy'] is shares
    assert shelf.chapter_notes(book)[0]['plot']=='剧情摘要'


@pytest.mark.asyncio
async def test_autonomous_discovery_accepts_renamed_source_and_defers_body(tmp_path):
    request = Mock(side_effect=[
        {'data': {'book_infos': [{'book_id':'101','book_name':'旧书名','author':'同一作者'}]}},
        {'data': {'chapterListWithVolume': [[{'itemId':'200','needPay':0}]]}}])
    pick = AsyncMock(return_value={'id':'101'})
    shelf = NovelShelf(tmp_path, {'novel_fanqie_enabled':True}, AsyncMock(), request=request,
                       rank=lambda page:[ranked_book()], detail_page=lambda book:book)
    result = await shelf.discover(pick)
    assert result['id'] == 'fanqie-101'
    assert result['title'] == '新书名'
    assert [call.args[0] for call in request.call_args_list] == ['detail','catalog']
    assert not shelf.can_discover()


@pytest.mark.asyncio
async def test_declined_official_books_do_not_contact_chapter_provider(tmp_path):
    request = Mock()
    shelf = NovelShelf(tmp_path, {'novel_fanqie_enabled':True}, AsyncMock(), request=request,
                       rank=lambda page:[ranked_book()], detail_page=lambda book:book)
    assert (await shelf.discover(AsyncMock(return_value={'id':''})))['state'] == 'chose_no_book'
    request.assert_not_called()


def test_different_id_requires_more_evidence_than_author(tmp_path):
    request = Mock(side_effect=[
        {'data': {'book_infos': []}},
        {'data': {'ret_data': [{'book_id':'102','title':'旧书名','author':'同一作者'},
                               {'book_id':'103','title':'另一本','author':'同一作者'}]}},
        {'data': {'book_infos': [{'book_id':'102','book_name':'旧书名','author':'同一作者','first_chapter_item_id':'200'}]}},
        {'data': {'book_infos': [{'book_id':'103','book_name':'另一本','author':'同一作者','first_chapter_item_id':'300'}]}}])
    shelf = NovelShelf(tmp_path, {'novel_fanqie_enabled':True}, AsyncMock(), request=request)
    assert shelf._match(ranked_book())['book_id'] == '102'


@pytest.mark.asyncio
async def test_preview_never_reports_full_completion(tmp_path):
    request=Mock(side_effect=[
        {'data': {'chapterListWithVolume': [[{'itemId':'12','needPay':0}]]}},
        {'content':'这一章的正文'}])
    shelf=NovelShelf(tmp_path,{'novel_fanqie_enabled':True},
                     AsyncMock(return_value={'plot':'简记','keep_reading':True,'want_full':True}),request=request)
    key=shelf.add('123','一本书')['id']
    assert (await shelf.read(key))['state']=='preview_complete'
    assert shelf.status()[0]['label']=='want'
    assert shelf.status()[0]['shelf']=='preview'


def test_incomplete_download_stays_off_formal_shelf_and_resumes(tmp_path,monkeypatch):
    now=[100.]
    request=Mock(return_value={'data':{'chapterListWithVolume': [[{'itemId':'12','needPay':0}]]}})
    shelf=NovelShelf(tmp_path,{'novel_fanqie_enabled':True},AsyncMock(),request=request,clock=lambda:now[0])
    key=shelf.add('123','一本书')['id']
    shelf.label(key,'want')
    shelf.schedule_full(key,'2026-01')
    monkeypatch.setattr(shelf,'_full_manifest',lambda *args:[('第一章','12'),('第二章','13')])
    monkeypatch.setattr(shelf,'_download_chapter',lambda item:(item,'正文') if item=='12' else None)
    assert shelf.download_full_batch(key)['downloaded']==1
    assert all(item['shelf']=='preview' for item in shelf.status())
    now[0]+=65
    fetch=Mock(return_value=('13','第二章正文'))
    monkeypatch.setattr(shelf,'_download_chapter',fetch)
    assert shelf.download_full_batch(key)['state']=='completed'
    fetch.assert_called_once_with('13')
    full=next(item for item in shelf.status() if item['shelf']=='formal')
    assert full['finished_chapters']==0


@pytest.mark.asyncio
async def test_abandoned_preview_is_excluded_and_weekly_choice_is_monday_only(tmp_path):
    tz=timezone(timedelta(hours=8))
    sunday=datetime(2026,11,22,12,tzinfo=tz)
    now=[sunday.timestamp()]
    request=Mock(return_value={'data':{'chapterListWithVolume':[[{'itemId':'12','needPay':0}]]}})
    shelf=NovelShelf(tmp_path,{'novel_fanqie_enabled':True},AsyncMock(),request=request,clock=lambda:now[0])
    first=shelf.add('123','旧书')['id']
    with pytest.raises(CapabilityError,match='还有一本在试读'):
        shelf.add('456','新书')
    shelf.label(first,'trash')
    assert shelf.discarded()==[{'id':first,'title':'旧书'}]
    with pytest.raises(CapabilityError,match='垃圾桶'):
        shelf.add('123','改名了')
    second=shelf.add('456','新书')['id']
    shelf.label(second,'want')
    choose=AsyncMock(return_value={'id':second})
    assert (await shelf.full_tick(choose))['state']=='no_weekly_selection_due'
    choose.assert_not_awaited()
    now[0]+=86400
    assert (await shelf.full_tick(choose))['state']=='queued'
    assert shelf.schedule_full(second,'2026-48')['state']=='already_selected'
