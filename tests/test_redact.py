"""평가셋 원문 가리기·복원: 글자 하나 다르지 않게 되살리고, 가린 공개본에는 원문 20자 이상이 남지 않는다."""
from ragkit.redact import redact, restore, whole_texts

LINES = {"D": ["제5조(임용권자) 가나다라마바사 아자차카타파하 가나다라마바사 아자차카타", "| 수당 | 월 12,345원 |"],
         "S": ["다른 문서의 문장 하나둘셋넷다섯여섯일곱여덟아홉열"]}
W = whole_texts(LINES)


def test_roundtrip_exact_with_whitespace_and_literals():
    for t in ["답: 제5조(임용권자) 가나다라마바사  아자차카타파하 가나다라 마바사 입니다",
              "짧은 답", "", "앞말 다른 문서의 문장 하나둘셋넷다섯여섯일곱 뒷말"]:
        v = redact(t, ["D", "S"], W)
        assert restore(v, W) == t
    v = redact("제5조(임용권자) 가나다라마바사 아자차카타파하", ["D"], W)
    assert isinstance(v, dict) and all(not isinstance(p, str) or len(p.replace(" ", "")) < 20 for p in v["pieces"])


def test_short_text_kept_as_is():
    assert redact("| 수당 | 월 12,345원 |", ["D"], W) == "| 수당 | 월 12,345원 |"   # 20자 미만은 그대로
