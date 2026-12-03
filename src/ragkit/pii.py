"""PII 스캔·마스킹(P2, R-064). 파싱 결과(Markdown)를 청킹하기 전에 마스킹한다.

규칙은 결과를 보고 고치되, 사람 검수(샘플 50건) 전에 고정한다. 바꾸면 PII_VERSION을 올린다.
마스킹 기록에는 원문 값을 남기지 않는다(유형·위치·앞뒤 문맥의 마스킹된 형태만).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

PII_VERSION = 1

# 이름 앞에 오는 표지어(양식의 '성명: 홍길동' 등). '이사장은'처럼 직함 뒤 조사는 이름이 아니다.
NAME_KEYS = r"(?:성\s*명|이\s*름|담당자|작성자|확인자|신청인|대표자|보고자|결재자|수령인|입회인)"
NOT_NAMES = {"직위", "직급", "소속", "부서", "서명", "날인", "인", "생년월일", "주소", "연락처", "전화", "기관", "본인",
             "성명", "작성", "확인", "기재", "란", "및", "등", "또는", "의", "은", "는", "이", "가", "을", "를", "에게"}

PATTERNS = [
    ("RRN", re.compile(r"(?<!\d)\d{6}\s?[-–]\s?[1-8]\d{6}(?!\d)")),                     # 주민·외국인등록번호
    ("EMAIL", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("PHONE", re.compile(r"(?<![\d-])(?:\(0\d{1,2}\)\s?|0\d{1,2}[-.)\s])\d{3,4}[-.\s]\d{4}(?![\d-])")),
    ("PHONE", re.compile(r"(?<!\d)01[016789][-\s]?\d{3,4}[-\s]?\d{4}(?!\d)")),
    ("ACCOUNT", re.compile(r"(?<=계좌)[^\d\n]{0,12}?(\d{2,6}(?:-\d{2,8}){1,4})")),          # '계좌(번호) : 000-000-00000'
]
# 이름: 표지어 + ':'·표 칸('|') + 흔한 성씨로 시작하는 2~4자 + 뒤에 한글이 바로 붙지 않음.
# v1 초안(표지어 뒤 아무 2~4자)은 200문서에서 150건 모두 일반 단어(지정·상기·로부터…)였다(R-064 스캔).
SURNAMES = set("김이박최정강조윤장임한오서신권황안송류유전홍고문양손배백허남심노하곽성차주우구민진나엄채원천방공현함변염여추도소석선설마길연위표명기반왕금옥육인맹제모탁국어은편용예경봉")
# 표 칸('|') 조건은 빈 양식 머리글(| 성명 | 연령 |)을 이름으로 잡아 뺐고, 이름은 3자(성 1 + 이름 2)로 제한,
# 조사로 끝나면 이름이 아님(예산에·현금의). 이 코퍼스의 양식은 이름 칸이 비어 있어 실제 이름은 거의 없다.
NAME_RE = re.compile(NAME_KEYS + r"\s*[:：]\s*([가-힣]{3})(?=$|[\s,)\]|/·])")
PARTICLE_END = set("에의은는이가을를와과로도만")
TAG = {"RRN": "[주민번호]", "EMAIL": "[이메일]", "PHONE": "[전화번호]", "NAME": "[이름]", "ACCOUNT": "[계좌번호]"}


@dataclass(frozen=True)
class Hit:
    kind: str
    start: int
    end: int


def scan(text: str) -> list[Hit]:
    hits = [Hit(k, m.start(m.lastindex or 0), m.end(m.lastindex or 0)) for k, rx in PATTERNS for m in rx.finditer(text)]
    for m in NAME_RE.finditer(text):
        name = m.group(1)
        if name[0] in SURNAMES and name[-1] not in PARTICLE_END and name not in NOT_NAMES and not any(name.startswith(w) for w in ("직위", "소속", "부서", "생년", "주소", "연락")):
            hits.append(Hit("NAME", m.start(1), m.end(1)))
    hits.sort(key=lambda h: (h.start, -h.end))
    out: list[Hit] = []
    for h in hits:                      # 겹치면 먼저 시작한(길게 잡은) 것만
        if not out or h.start >= out[-1].end:
            out.append(h)
    return out


def mask(text: str) -> tuple[str, list[Hit]]:
    hits = scan(text)
    parts, pos = [], 0
    for h in hits:
        parts += [text[pos:h.start], TAG[h.kind]]
        pos = h.end
    parts.append(text[pos:])
    return "".join(parts), hits
