# P5 버전 테이블 원천: v2b 코퍼스 규정마다 국가법령정보센터 연혁(schlPubRulHstListR.do)을 받아 data/v2/version_history.json에 저장(메타데이터만, 원문 없음).
# 실행: .venv/bin/python scripts/v2_version_history.py  (요청 간격 collect_lawgo.DELAY, 중간 저장·재개)
import sys,re,html,json,csv;sys.path.insert(0,'scripts');import collect_lawgo as C
docs={l.strip() for l in open('data/manifests/corpus_v2b.txt') if l.strip() and not l.startswith('#')}
seqs={}
for f in ('data/manifests/lawgo.csv','data/manifests/lawgo_v2.csv','data/manifests/lawgo_v2b.csv'):
    for r in csv.DictReader(open(f,encoding='utf-8')):
        if r['doc_id'] in docs: seqs.setdefault(r['page_url'].split('=')[-1],[]).append(r['doc_id'])
out={}
p='data/v2/version_history.json'
try: out=json.load(open(p))
except Exception: pass
for s in sorted(seqs):
    if s in out: continue
    t=C._req(C.BASE+"schlPubRulHstListR.do",{"schlPubRulSeq":s}).decode('utf-8','replace')
    rows=[]
    for k,seq,body in re.findall(r"schlPubRulViewHst\('(\w)'\s*,\s*'(\d+)'[^)]*\)[^>]*>(.*?)</a>",t,re.S):
        txt=re.sub(r'\s+',' ',html.unescape(re.sub('<[^>]+>','',body))).strip()
        m=re.search(r'\[시행 ([\d. ]+)\]\s*\[[^,]*,\s*([\d. ]+),\s*([^\]]+)\]',txt)
        rows.append({"seq":seq,"eff":m.group(1).strip() if m else "","issued":m.group(2).strip() if m else "","kind":m.group(3).strip() if m else "","text":txt[:160]})
    out[s]={"docs":seqs[s],"versions":rows}
    json.dump(out,open(p,'w'),ensure_ascii=False)
print('done',len(out),len(seqs))
