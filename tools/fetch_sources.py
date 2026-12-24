import requests
from pathlib import Path
cache=Path(__file__).resolve().parent.parent/'.cache'
cache.mkdir(exist_ok=True)
files={
 'ecdict.csv':'https://raw.githubusercontent.com/skywind3000/ECDICT/master/ecdict.csv',
 'jp-zh.json':'https://raw.githubusercontent.com/lxl66566/Japanese-Chinese-thesaurus/main/final.json',
 'ECDICT-LICENSE.txt':'https://raw.githubusercontent.com/skywind3000/ECDICT/master/LICENSE',
 'JP-THESAURUS-LICENSE.txt':'https://raw.githubusercontent.com/lxl66566/Japanese-Chinese-thesaurus/main/LICENSE',
}
for name,url in files.items():
 p=cache/name
 if p.exists() and p.stat().st_size>0: print('cached',name,p.stat().st_size); continue
 r=requests.get(url,timeout=120); r.raise_for_status(); p.write_bytes(r.content); print('saved',name,len(r.content))

