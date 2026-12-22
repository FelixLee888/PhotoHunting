import {test} from 'node:test';
import assert from 'node:assert/strict';
import {detailLevel,prepareRing,projection,projectVector,ringVisible,renderPixelRatio,traceRing,unitVector} from '../lib/globeGeometry.ts';
const rad=n=>n*Math.PI/180;
function original(lon,lat,clon,clat,cx,cy,r) {
 const phi=rad(lat),lambda=rad(lon-clon),phi0=rad(clat);
 return {depth:Math.sin(phi0)*Math.sin(phi)+Math.cos(phi0)*Math.cos(phi)*Math.cos(lambda),
 x:cx+r*Math.cos(phi)*Math.sin(lambda),
 y:cy-r*(Math.cos(phi0)*Math.sin(phi)-Math.sin(phi0)*Math.cos(phi)*Math.cos(lambda))};
}
test('matrix projection preserves the existing globe orientation including poles and date line',()=>{
 for(const center of [[0,0],[179,62],[-179,-62],[42,90]])for(const point of [[-180,0],[180,70],[0,-90],[72,34],[-78,-24]]){
  const view=projection(...center,500,350,2100);const actual=projectVector(unitVector(...point),view);
  const expected=original(...point,...center,500,350,2100);
  for(const k of ['x','y','depth'])assert.ok(Math.abs(actual[k]-expected[k])<1e-8,k);
 }
});
test('viewport culling removes back-facing and off-screen geometry without removing visible rings',()=>{
 const visible=prepareRing('front',[[-2,-2],[2,-2],[2,2],[-2,2],[-2,-2]]);
 const back=prepareRing('back',[[177,-2],[179,-2],[179,2],[177,2],[177,-2]]);
 const outside=prepareRing('outside',[[40,20],[42,20],[42,22],[40,22],[40,20]]);
 const view=projection(0,0,300,200,1800);
 assert.equal(ringVisible(visible,view,600,400),true);
 assert.equal(ringVisible(back,view,600,400),false);
 assert.equal(ringVisible(outside,view,600,400),false);
 const calls=[];assert.equal(traceRing({moveTo:(...a)=>calls.push(['M',...a]),lineTo:(...a)=>calls.push(['L',...a])},visible,view),5);
 assert.equal(calls[0][0],'M');assert.equal(calls.filter(v=>v[0]==='L').length,4);
});
test('detail grows with zoom, drops during gestures, and restores after settling',()=>{
 assert.equal(detailLevel(1,false),'world');assert.equal(detailLevel(3,false),'regional');
 assert.equal(detailLevel(8,false),'detail');assert.equal(detailLevel(8,true),'regional');
 assert.equal(detailLevel(3,true),'world');assert.equal(detailLevel(8,false),'detail');
});
test('interaction and TV pixel budgets stay bounded while settled retina views sharpen',()=>{
 assert.equal(renderPixelRatio(3,390,844,true,false),1);
 assert.equal(renderPixelRatio(3,390,844,false,false),2);
 assert.equal(renderPixelRatio(3,390,844,false,true),1);
 const ratio=renderPixelRatio(3,3840,2160,false,false);
 assert.ok(3840*2160*ratio*ratio<=8_000_001);
});
