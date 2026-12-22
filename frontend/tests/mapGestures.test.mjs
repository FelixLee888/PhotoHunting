import { test } from 'node:test';
import assert from 'node:assert/strict';
import { MapGestures } from '../lib/mapGestures.ts';
const camera = { longitude: 0, latitude: 0, zoom: 1 };
test('pinch zoom, limits and remaining finger continue without a camera jump', () => {
 const g = new MapGestures();
 g.start(1,{x:0,y:0},camera);
 g.start(2,{x:100,y:0},camera);
 let pose = g.move(2,{x:200,y:0},5);
 assert.equal(pose.zoom,2);
 assert.equal(g.end(2,{x:200,y:0},pose),false);
 assert.deepEqual(g.move(1,{x:0,y:0},5),pose);
 assert.equal(g.end(1,{x:0,y:0},pose),false);
 assert.equal(g.active,false);
 g.start(1,{x:0,y:0},camera);g.start(2,{x:100,y:0},camera);
 assert.equal(g.move(2,{x:1000,y:0},5).zoom,5);
 assert.equal(g.move(2,{x:1,y:0},5).zoom,.72);
});
test('two-finger pan preserves scale', () => {
 const g=new MapGestures();
 g.start(1,{x:0,y:0},camera);g.start(2,{x:100,y:0},camera);
 g.move(1,{x:20,y:20},5);
 const p=g.move(2,{x:120,y:20},5);
 assert.equal(p.zoom,1);assert.equal(p.latitude,4);
 assert.ok(Math.abs(p.longitude+5.6)<.001);
});
test('taps select, drags and cancellations do not', () => {
 const g=new MapGestures();
 g.start(1,{x:0,y:0},camera);
 assert.equal(g.end(1,{x:1,y:2},camera),true);
 g.start(1,{x:0,y:0},camera);
 g.move(1,{x:100,y:0},5);g.move(1,{x:0,y:0},5);
 assert.equal(g.end(1,{x:0,y:0},camera),false);
 g.start(1,{x:0,y:0},camera);
 assert.equal(g.end(1,{x:0,y:0},camera,true),false);
 assert.equal(g.active,false);
 assert.equal(g.move(1,{x:1,y:1},5),null);
 assert.equal(g.end(1,{x:0,y:0},camera),false);
});
