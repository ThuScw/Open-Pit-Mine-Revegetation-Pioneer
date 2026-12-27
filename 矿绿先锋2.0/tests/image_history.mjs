import test from 'node:test';
import assert from 'node:assert/strict';
import {imagery} from '../web/imagery.js';
import {photoFor, photoOptions} from '../web/mine-basemap.js';
import {selectedPhotos, mayPhotos} from '../web/overview-photos.js';
import {annual, defaultPhoto, stops, sameSeason, mountTimeline} from '../web/image-history.js';

test('the default rail pairs two clear, distinct early-summer observations per year', () => {
  assert.equal(annual.length,18);
  assert.equal(defaultPhoto,annual.at(-1));
  assert.equal(defaultPhoto.id,'2026-06-11');
  assert.equal(new Set(annual.map(p=>p.date)).size,18);
  for(const [i,photo] of annual.entries()){
    const year=2018+Math.floor(i/2);
    assert.equal(photo.date.slice(0,4),String(year));
    const later=i%2===1;
    const days=Math.abs(Date.parse(photo.date)-Date.parse(year+(later?'-06-08':'-05-21')))/86400000;
    assert.ok(days<=(later?16:12));
    if(later){
      assert.equal(photo,stops[4*Math.floor(i/2)+1]);
      assert.ok(Date.parse(photo.date)-Date.parse(annual[i-1].date)>=5*86400000);
    }
    assert.ok(photo.cloud<=.5 && photo.snow===0);
    const metrics=(later?selectedPhotos:mayPhotos).find(row=>row.id===photo.id);
    assert.ok(metrics.blockedPct<=.1 && metrics.worstPct<=1);
    assert.ok(metrics.contrast>=40 && metrics.detail>=3.9);
  }
  assert.deepEqual(annual.filter(p=>p.date.startsWith('2022')).map(p=>p.id),['2022-05-18','2022-05-23']);
  for(const id of ['2024-07-11','2018-10-21','2020-10-20','2026-12-20']){
    assert.ok(!stops.includes(photoFor(id)));
    assert.ok(imagery.includes(photoFor(id)));
  }
});

test('the quarterly rail selects one actual image for each season and year', () => {
  assert.equal(stops.length, 36);
  stops.forEach((image, i) => {
    assert.equal(Number(image.date.slice(0,4)), 2018+Math.floor(i/4));
    assert.equal(Math.floor((Number(image.date.slice(5,7))-1)/3), i%4);
    assert.equal(image, photoFor(image.id));
    assert.ok(image.cloud<=2 && image.snow<=.5);
    assert.ok(selectedPhotos[i].blockedPct<=1 && selectedPhotos[i].worstPct<=4);
    assert.ok(selectedPhotos[i].contrast>=40 && selectedPhotos[i].detail>=3.9);
    const next=sameSeason(image, '2026');
    assert.equal(next.date.slice(0,4), '2026');
    assert.equal(Math.floor((Number(next.date.slice(5,7))-1)/3), i%4);
  });
});

test('all 677 passes are individually selectable including the two pairs on shared dates', () => {
  const html=photoOptions('2026-12-23');
  const keys=[...html.matchAll(/<option value="([^"]+)"/g)].map(m=>m[1]);
  assert.equal(keys.length,677);
  assert.equal(new Set(keys).size,677);
  assert.equal(keys.filter(k=>k.startsWith('2026-')).length,85);
  assert.equal(keys.filter(k=>k.startsWith('2018-')).length,68);
  assert.equal(imagery.length,677);
  for(const key of keys)assert.equal(photoFor(key).id,key);
  assert.equal(new Set(imagery.map(p=>p.date)).size,675);
});

function createRail(initial=defaultPhoto,options={}) {
  const control=dataset=>({dataset,style:{setProperty(){}},classList:{toggle(){}},setAttribute(name,value){this[name]=value;}});
  const slider=control(), picker=control(), ticks={};
  const years=Array.from({length:9},(_,i)=>control({year:String(2018+i)}));
  const modes=['annual','quarter','scene'].map(interval=>control({interval}));
  const step=[-1,1].map(n=>control({step:String(n)}));
  const play=control(), time={}, count={}, caption={querySelector:q=>q==='time'?time:count};
  const doc=new EventTarget();
  const root={ownerDocument:doc,querySelector:q=>({'input':slider,'#overview-photo':picker,'.sat-ticks':ticks,'.sat-play':play})[q],
    querySelectorAll:q=>({'[data-year]':years,'[data-interval]':modes,'[data-step]':step})[q]};
  const view={querySelector:q=>q==='.sat-caption'?caption:root};
  const frames=[];
  const dispose=mountTimeline(view,initial,(p,image)=>frames.push({p,image}),{prepare:async p=>p.url,...options});
  return {slider,picker,years,modes,step,ticks,play,doc,time,count,caption,dispose,frames};
}

test('dragging, date picker, arrow steps and year buttons stay synchronized', () => {
  const {slider,picker,years,modes,step,frames,ticks}=createRail(photoFor('2026-12-23'));
  const shown=()=>frames.at(-1).p;
  assert.equal(slider.max,'17');
  assert.equal((ticks.innerHTML.match(/<i /g)||[]).length,18);
  assert.equal((ticks.innerHTML.match(/class="mark"/g)||[]).length,9);
  assert.equal(shown(),defaultPhoto);
  assert.equal(picker.value,defaultPhoto.id);
  for(let i=0;i<18;i++){
    slider.value=String(i);slider.oninput();
    assert.equal(shown(),annual[i]);
    assert.equal(slider.value,String(i));
    assert.equal(years[Math.floor(i/2)]['aria-pressed'],'true');
  }
  years[4].onclick();
  assert.equal(shown().id,'2022-05-18');
  step[1].onclick();
  assert.equal(shown().id,'2022-05-23');
  assert.equal(slider.value,'9');
  picker.value='2024-05-17';picker.onchange();
  assert.equal(slider.value,'12');
  assert.equal(modes[0]['aria-pressed'],'true');
  picker.value='2024-07-11';picker.onchange();
  assert.equal(shown().id,'2024-07-11');
  assert.equal(modes[2]['aria-pressed'],'true');
  modes[0].onclick();
  assert.equal(shown().id,'2024-06-06');
  modes[1].onclick();
  assert.equal(slider.max,'35');
  for(let i=0;i<=35;i++){
    slider.value=String(i);slider.oninput();
    assert.equal(shown(), stops[i]);
    assert.equal(picker.value,shown().id);
  }
  years[0].onclick();
  assert.equal(shown(),stops[3]);
  modes[2].onclick();
  assert.equal(slider.max,'676');
  picker.value='2024-12-08-S2A';picker.onchange();
  step[1].onclick();
  assert.equal(shown().id,'2024-12-08-S2C');
  picker.value='2026-12-23';picker.onchange();
  assert.equal(slider.value,'676');
  assert.equal(step[1].disabled,true);
  slider.value='0';slider.oninput();
  assert.equal(step[0].disabled,true);
  modes[1].onclick();
  assert.equal(shown(),stops[0]);
  assert.equal(slider.value,'0');
  modes[0].onclick();
  assert.equal(shown(),annual[0]);
  years[8].onclick();
  assert.equal(shown().id,'2026-05-14');
  step[1].onclick();
  assert.equal(shown(),defaultPhoto);
});

function clock(t) {
  t.mock.timers.enable({apis:['setTimeout']});
  return async ms=>{
    t.mock.timers.tick(ms);
    // Settle image decoding and the pending display callback.
    await new Promise(resolve=>setImmediate(resolve));
  };
}

test('play one complete pass per mode at 500 ms per photo, including both satellites on shared dates',async t=>{
  const tick=clock(t);
  const {play,modes,slider,picker,frames,time,count,caption}=createRail();
  const scenes=[...imagery].sort((a,b)=>a.date.localeCompare(b.date)||a.id.localeCompare(b.id));
  const delay=500;
  for(const [mode,list] of [annual,stops,scenes].entries()){
    modes[mode].onclick();
    assert.equal(play.textContent,'播放');
    play.onclick();
    assert.equal(play.textContent,'暂停');
    for(const [i,p] of list.entries()){
      if(i>0){
        await tick(delay-1);
        assert.equal(slider.value,String(i-1));
      }
      await tick(i?1:0);
      assert.equal(picker.value,p.id);
      assert.equal(slider.value,String(i));
      assert.equal(time.textContent,p.date);
      assert.equal(count.textContent,(i+1)+' / '+list.length);
      assert.equal(caption.hidden,false);
      assert.equal(frames.at(-1).image,p.url);
    }
    assert.equal(play.textContent,'播放');
    await tick(10000);
    assert.equal(picker.value,list.at(-1).id);
  }
  play.onclick();
  await tick(0);
  assert.equal(picker.value,scenes[0].id);
  play.onclick();
});

test('modes pause separately, resume from their own dates and respect manual seeks',async t=>{
  const tick=clock(t);
  const {play,modes,slider,picker,step,years,doc,dispose}=createRail();
  play.onclick();
  await tick(0);
  await tick(500);
  play.onclick();
  await tick(6000);
  assert.equal(picker.value,annual[1].id);
  play.onclick();
  await tick(500);
  assert.equal(picker.value,annual[2].id);
  modes[1].onclick();
  assert.equal(play.textContent,'播放');
  play.onclick();
  await tick(0);
  await tick(500);
  modes[0].onclick();
  assert.equal(picker.value,annual[2].id);
  modes[1].onclick();
  assert.equal(picker.value,stops[1].id);
  play.onclick();
  slider.value='5';slider.oninput();
  await tick(5000);
  assert.equal(picker.value,stops[5].id);
  play.onclick();
  step[1].onclick();
  assert.equal(play.textContent,'播放');
  assert.equal(picker.value,stops[6].id);
  play.onclick();
  years[5].onclick();
  assert.equal(play.textContent,'播放');
  play.onclick();
  picker.value='2024-12-08-S2A';picker.onchange();
  assert.equal(play.textContent,'播放');
  assert.equal(picker.value,'2024-12-08-S2A');
  play.onclick();
  await tick(500);
  assert.equal(picker.value,'2024-12-08-S2C');
  doc.hidden=true;
  doc.dispatchEvent(new Event('visibilitychange'));
  assert.equal(play.textContent,'播放');
  doc.hidden=false;
  play.onclick();
  dispose();
  await tick(5000);
  assert.equal(picker.value,'2024-12-08-S2C');
});

test('a pending or failed frame cannot overwrite another date',async t=>{
  const tick=clock(t);
  const pending=Promise.withResolvers();
  const errors=[];
  const {play,slider,years}=createRail(defaultPhoto,{prepare:()=>pending.promise,notify:m=>errors.push(m)});
  play.onclick();
  await tick(0);
  years[3].onclick();
  pending.resolve('late image');
  await tick(9000);
  assert.equal(slider.value,'6');
  assert.equal(errors.length,0);
  const failed=createRail(defaultPhoto,{prepare:async()=>{throw Error('decode');},notify:m=>errors.push(m)});
  failed.play.onclick();
  await tick(0);
  assert.equal(failed.picker.value,defaultPhoto.id);
  assert.equal(failed.play.textContent,'播放');
  assert.equal(errors.length,1);
});