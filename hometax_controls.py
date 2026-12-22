"""홈택스 선택 항목 탐색: 접근성 이름과 실제 연결 label을 함께 확인한다."""
import re
from functools import lru_cache


# Match the option, not its position. Only allow known group captions and suffixes.
@lru_cache(maxsize=16)
def radio_name(name):
    labels = {
        '전자세금계산서': ('전자세금계산서', '세금계산서', '전자세금계산서(과세)'),
        '전자계산서': ('전자계산서', '계산서', '전자계산서(면세)'),
    }.get(name, (name,))
    choices = '|'.join(r'\s*'.join(map(re.escape, label)) for label in labels)
    prefix = r'[*＊]?\s*(?:(?:분류|구분|작성일자|전자\(세금\)계산서구분|계산서구분|계산서종류|종류|매입매출구분|매출매입구분|조회구분|조회기간)\s*[:：]?\s*)?'
    return re.compile(r'^\s*'+prefix+'(?:'+choices+r')(?:\s*선택(?:됨)?)?\s*$')


RADIOS='input[type="radio"], [role="radio"]'
# 실제 DOM에서 연결 관계를 읽기만 한다. 입력값/인증정보/페이지 본문은 수집하지 않는다.
FIND_RADIOS=r'''(target) => {
  const norm = s => (s || '').replace(/\s+/g, '').replace(/선택$/, '');
  const visible = e => !!e && e.getClientRects().length > 0 &&
    getComputedStyle(e).visibility !== 'hidden' && getComputedStyle(e).display !== 'none';
  const nodes = [...document.querySelectorAll('input[type="radio"], [role="radio"]')];
  const labels = [...document.querySelectorAll('label')];
  const found = [];
  nodes.forEach((e, index) => {
    // 네이티브 input을 감싼 중복 ARIA 컨테이너는 별도 후보로 세지 않는다.
    if (e.tagName !== 'INPUT' && e.querySelector('input[type="radio"]')) return;
    const linked = [...(e.labels || [])];
    const names = [e.getAttribute('aria-label'), e.getAttribute('title'), ...linked.map(l => l.textContent)];
    const ids = (e.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean);
    names.push(ids.map(id => document.getElementById(id)?.textContent || '').join(' '));
    if (e.getAttribute('role') === 'radio') names.push(e.textContent);
    // 레거시 WebSquare의 label 연결이 없는 한 항목 컨테이너도 제한적으로 지원한다.
    const parent = e.parentElement;
    if (parent && parent.querySelectorAll('input[type="radio"], [role="radio"]').length === 1)
      names.push(parent.textContent);
    if (!names.some(name => norm(name) === norm(target))) return;
    const label = linked.find(visible);
    if (!visible(e) && !label) return;
    found.push({index, label: label ? labels.indexOf(label) : null, native: e.tagName === 'INPUT'});
  });
  return found;
}'''


def candidates(frame,name):
    return frame.evaluate(FIND_RADIOS,name)


def locate_radio(frame,name):
    """DOM 순서의 첫 항목을 임의 선택하지 않고, 정확히 하나인 후보만 사용한다."""
    found=candidates(frame,name)
    if len(found)==1:
        item=found[0];control=frame.locator(RADIOS).nth(item['index'])
        click=frame.locator('label').nth(item['label']) if item['label'] is not None else control
        return control,click
    if len(found)>1:raise ValueError(f'{name}: 연결된 선택 항목 {len(found)}개. 같은 조회 화면/팝업을 하나만 열어 주세요.')
    # 웹 컴포넌트 접근성 트리에만 노출되는 경우도 지원한다.
    role=frame.get_by_role('radio',name=radio_name(name))
    visible=[role.nth(i) for i in range(role.count()) if role.nth(i).is_visible()]
    if len(visible)==1:return visible[0],visible[0]
    raise ValueError(f'{name}: 연결된 선택 항목을 찾지 못했습니다(화면 후보 {len(visible)}개).')


def selected(control):
    value=control.get_attribute('aria-checked')
    if value in ('true','false'):return value=='true'
    return control.is_checked()


# 홈택스의 즐겨찾기, 전체 메뉴, 접근성 이름에 쓰이는 표기만 허용한다.
# 예를 들어 '합계표 조회'를 '합계표 제출'이나 '합계표 조회 내역 삭제'와 혼동하면 안 된다.
PARTNER_NAMES = {'거래처상호', '거래처상호명'}
PARTNER_NUMBERS = {'거래처등록번호', '거래처사업자등록번호', '거래처(사업자)등록번호'}
PARTNER_SORTS = PARTNER_NAMES | PARTNER_NUMBERS

CONTROL_NAMES = {
    '공동·금융인증': ('공동ㆍ금융인증', '공동/금융인증', '공동금융인증'),
    '공동·금융인증서': ('공동ㆍ금융인증서', '공동/금융인증서', '공동금융인증서', '공동인증서 로그인'),
    '하드디스크 이동식': ('하드디스크/이동식', '하드디스크·이동식', '하드디스크 이동식디스크'),
    '나의 메뉴': ('나의 메뉴 열기', '나의 메뉴 펼치기', '나의 메뉴 보기', '나의 메뉴 바로가기'),
    '합계표 조회': tuple(prefix + '합계표 조회' + suffix
                       for prefix in ('', '전자(세금)계산서', '전자세금계산서', '전자계산서', '(세금)계산서')
                       for suffix in ('', '바로가기', '메뉴', '새창', '(새창)')),
    '조회': ('조회하기',),
    '명세서 조회': ('명세서 조회하기',),
    '파일내려받기': ('파일 다운로드',),
}


@lru_cache(maxsize=32)
def control_name(name):
    names = set(CONTROL_NAMES.get(name, ())) | {name}
    return re.compile(r'^\s*(?:'+'|'.join(
        r'\s*'.join(map(re.escape, re.sub(r'\s+', '', item))) for item in sorted(names)
    )+r')\s*$')
