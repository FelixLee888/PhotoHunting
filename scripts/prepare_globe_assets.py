import json,math,argparse
from pathlib import Path
parser=argparse.ArgumentParser(description='Prepare compact Natural Earth globe detail assets')
parser.add_argument('--regional-source',type=Path,required=True)
parser.add_argument('--detail-source',type=Path,required=True)
parser.add_argument('--output',type=Path,default=Path(__file__).resolve().parents[1]/'frontend/public/data')
args=parser.parse_args();out=args.output;out.mkdir(parents=True,exist_ok=True)
def simplify(points,tolerance):
 if len(points)<=5:return [[round(v,4) for v in p[:2]] for p in points]
 keep={0,len(points)-1};stack=[(0,len(points)-1)];sq=tolerance*tolerance
 while stack:
  a,b=stack.pop();x,y=points[a][:2];dx=points[b][0]-x;dy=points[b][1]-y;length=dx*dx+dy*dy;best=sq;index=None
  for i in range(a+1,b):
   px,py=points[i][:2];t=max(0,min(1,((px-x)*dx+(py-y)*dy)/length)) if length else 0
   d=(px-x-t*dx)**2+(py-y-t*dy)**2
   if d>best:best=d;index=i
  if index is not None:keep.add(index);stack.extend([(a,index),(index,b)])
 result=[[round(v,4) for v in points[i][:2]] for i in sorted(keep)]
 # Keep tiny islands instead of collapsing their closed polygons.
 return result if len(result)>=4 else [[round(v,4) for v in p[:2]] for p in points]
def walk(value,tolerance):
 if value and isinstance(value[0],list) and value[0] and isinstance(value[0][0],(float,int)):return simplify(value,tolerance)
 return [walk(v,tolerance) for v in value]
def count(value):return len(value) if value and isinstance(value[0][0],(int,float)) else sum(map(count,value))
for scale,tol,name in [('50',.015,'regional'),('10',.007,'detail')]:
 raw=json.loads((args.regional_source if scale=='50' else args.detail_source).read_text());features=[]
 for f in raw['features']:
  g=f['geometry'];features.append({'name':f['properties']['ADMIN'],'type':g['type'],'coordinates':walk(g['coordinates'],tol)})
 data={'type':'FeatureCollection','source':'Natural Earth 5.1.2, public domain','scale':'1:'+scale+'000000','features':features}
 p=out/('atlas-country-shapes-'+name+'.json');p.write_text(json.dumps(data,separators=(',',':'),ensure_ascii=False));print(name,len(features),sum(count(f['coordinates']) for f in features),p.stat().st_size)
