import {test} from 'node:test';
import assert from 'node:assert/strict';
import {adjustPixels,neutralTone} from '../lib/photoAdjustments.ts';
test('neutral leaves every original channel including alpha untouched',()=>{
 const pixels=new Uint8ClampedArray([0,128,255,77,42,57,88,255]),expected=pixels.slice();
 adjustPixels(pixels,2,1,neutralTone);assert.deepEqual(pixels,expected);
});
test('shadows lift darker pixels more than highlights and preserve alpha',()=>{
 const pixels=new Uint8ClampedArray([25,25,25,77,230,230,230,255]);
 adjustPixels(pixels,2,1,{...neutralTone,shadows:50});
 assert.ok(pixels[0]-25>pixels[4]-230);assert.equal(pixels[3],77);assert.equal(pixels[7],255);
});
test('white balance warms and cools reversibly around neutral gray',()=>{
 const warm=new Uint8ClampedArray([128,128,128,255]),cool=warm.slice();
 adjustPixels(warm,1,1,{...neutralTone,warmth:50});adjustPixels(cool,1,1,{...neutralTone,warmth:-50});
 assert.ok(warm[0]>warm[2]);assert.ok(cool[0]<cool[2]);
});
test('vignette darkens corners without changing the center',()=>{
 const pixels=new Uint8ClampedArray(3*3*4).fill(200);
 adjustPixels(pixels,3,3,{...neutralTone,vignette:100});assert.ok(pixels[0]<pixels[16]);assert.equal(pixels[16],200);
});

const {applyColourFilter} = await import('../lib/photoAdjustments.ts');
test('colour filters modify output pixels without any browser filter API',()=>{
 const source=new Uint8ClampedArray([190,80,35,255,40,120,200,99]);
 for(const name of ['Vivid','Warm','Cool','Vintage','Sepia','Mono']){
  const result=source.slice();applyColourFilter(result,name);
  assert.notDeepEqual(result,source,name);
  assert.equal(result[3],255);assert.equal(result[7],99);
 }
 const unchanged=source.slice();applyColourFilter(unchanged,'None');assert.deepEqual(unchanged,source);
});
test('mono export pixels have equal RGB channels and warm/cool have distinct white balance',()=>{
 const mono=new Uint8ClampedArray([200,90,30,255]);applyColourFilter(mono,'Mono');assert.equal(mono[0],mono[1]);assert.equal(mono[1],mono[2]);
 const warm=new Uint8ClampedArray([128,128,128,255]),cool=warm.slice();applyColourFilter(warm,'Warm');applyColourFilter(cool,'Cool');
 assert.ok(warm[0]>warm[2]);assert.ok(cool[0]<cool[2]);
});
test('brightness and saturation work through the same browser-independent path',()=>{
 const dark=new Uint8ClampedArray([100,150,200,255]);applyColourFilter(dark,'None',0);assert.deepEqual([...dark],[0,0,0,255]);
 const mono=new Uint8ClampedArray([200,90,30,255]);applyColourFilter(mono,'None',100,100,0);assert.equal(mono[0],mono[1]);assert.equal(mono[1],mono[2]);
});
