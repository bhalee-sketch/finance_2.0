"""Dismiss only identifiable HomeTax notice windows and overlays."""
import re


def notice_text(text):
    compact=re.sub(r'\s+','',text or '')
    if any(word in compact for word in (
            '인증','비밀번호','로그인','로그아웃','오류','실패','동의','삭제','취소하시','다운로드','내려받기',
            '파일을받','신고','납부','결제','보안','설치','사업자선택','사용자선택','세션','접속연장',
            '개인정보','권한','전자서명','비정상','저장하시','변경하시','진행하시')):
        return False
    return any(word in compact for word in (
        '공지사항','서비스이용안내','이용시간안내','이벤트안내','서비스점검안내','시스템점검안내',
        '홈택스이용안내','오늘하루열지않','오늘하루보지않','오늘다시보지않'))


CLOSE = re.compile(r'^\s*(?:(?:팝업|창|레이어|공지사항)?\s*닫기|close|×|✕|X)\s*$', re.I)
SENSITIVE = 'input[type="password"],input[type="text"],input:not([type]),select,textarea,[contenteditable="true"]'


def informational(box, title=''):
    if not box.is_visible() or not notice_text(title+' '+box.inner_text(timeout=500)):
        return False
    fields=box.locator(SENSITIVE)
    return not any(fields.nth(i).is_visible() for i in range(fields.count()))


def close_notices(page):
    from hometax_download import is_hometax
    if page.is_closed() or not is_hometax(page.url):return 0
    count=0
    try:
        opener=page.opener()
        if (opener is not None and is_hometax(opener.url) and len(page.frames)==1
                and informational(page.locator('body'),page.title())):
            page.close()
            return 1
    except Exception:pass
    for frame in page.frames:
        if not is_hometax(frame.url):continue
        try:
            containers=frame.locator('[role="dialog"],dialog[open],.w2window,.w2popup,.layer_popup,.popup_wrap')
            size=min(containers.count(),20)
        except Exception:continue
        for index in reversed(range(size)):
            try:
                box=containers.nth(index)
                if not informational(box) or box.locator('iframe').count():continue
                for locator in (box.get_by_role('button',name=CLOSE),box.get_by_role('link',name=CLOSE),
                                box.get_by_title(CLOSE),box.get_by_alt_text(CLOSE)):
                    visible=[locator.nth(i) for i in range(locator.count()) if locator.nth(i).is_visible()]
                    if len(visible)==1:
                        visible[0].click(timeout=1000)
                        count+=1
                        break
            except Exception:continue
    return count


def successful_downloads(rows):
    from verifier import KINDS
    from hometax_download import READY_STATES
    return len(rows)==len(KINDS) and {r[0] for r in rows}==set(KINDS) and all(r[1] in READY_STATES for r in rows)
