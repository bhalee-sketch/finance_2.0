"""정기·보통예금 계좌 검색. 동일 이름도 계좌별로 보존한다."""
import re


def search_catalog(catalog,query):
    query=''.join(query.casefold().split())
    if not query:return []
    digits=query.replace('-','')
    digits=digits if digits.isdigit() else ''
    exact=[]
    matches=[]
    for key,entry in catalog.items():
        name=''.join(entry['name'].casefold().split())
        account=''.join(entry['account'].casefold().split())
        number=re.sub(r'\D','',account)
        if query in (name,account) or (digits and digits==number):
            exact.append(key)
        elif query in name or query in account or (digits and digits in number):
            matches.append(key)
    return exact or matches


def resolve_catalog(catalog,options,query):
    if query in options:return options[query]
    found=search_catalog(catalog,query)
    if not found:raise ValueError('계좌명 또는 코드를 입력하고 일치하는 계좌를 확인하세요.')
    if len(found)>1:raise ValueError(f'{len(found)}개 계좌가 일치합니다. 입력칸 오른쪽 화살표를 눌러 계좌를 선택하세요.')
    return found[0]
