import {imagery} from './imagery.js';
import {selectedPhotos, mayPhotos} from './overview-photos.js';
import {photoFor, photoOptions, photoLabel} from './mine-basemap.js';

const chronological = (a,b)=>a.date.localeCompare(b.date)||a.id.localeCompare(b.id);
const ordered = [...imagery].sort(chronological);
const years = [...new Set(ordered.map(p=>p.date.slice(0,4)))];
const quarter = p=>Math.floor((Number(p.date.slice(5,7))-1)/3);
// Curated rails point to the same images as the complete acquisition list.
export const stops = selectedPhotos.map(row=>photoFor(row.id));
export const annual = [
  ...mayPhotos.map(row=>photoFor(row.id)),
  ...stops.filter(photo=>quarter(photo)===1)
].sort(chronological);
export const defaultPhoto = annual.at(-1);

export function sameSeason(current,year) {
  return stops.find(p=>p.date.startsWith(year)&&quarter(p)===quarter(current));
}

const dwellMs = 500;

async function prepareFrame(photo) {
  const image = new Image();
  image.src = photo.url;
  await image.decode();
  return image;
}

const chevron = (direction,label)=>'<button type="button" data-step="'+direction+'" aria-label="'+label+'" title="'+label+'">'+
  '<svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="1.8" d="'+
  (direction<0?'M12 4l-6 6 6 6':'M8 4l6 6-6 6')+'"/></svg></button>';

export function timeline(photo) {
  return '<section class="sat-history" aria-label="卫星影像时间轴">'+
    '<div class="sat-head"><label class="sat-picker">Sentinel-2 <select id="overview-photo" aria-label="总览卫星影像日期">'+
    photoOptions(photo.id)+'</select></label>'+
    '<div class="sat-modes" role="group" aria-label="时间轴间隔"><button data-interval="annual" title="每年两景，5 月至 6 月">初夏同期</button><button data-interval="quarter">季度</button><button data-interval="scene">逐景</button></div>'+
    '<button type="button" class="sat-play">播放</button></div>'+
    '<div class="sat-track">'+chevron(-1,'上一期')+
    '<div class="sat-rail"><div class="sat-ticks" aria-hidden="true"></div><input type="range" min="0" step="1" aria-label="拖动查看历年卫星影像">'+
    '<div class="sat-years">'+years.map(year=>'<button data-year="'+year+'" title="查看 '+year+' 年同期影像">'+year+'</button>').join('')+'</div></div>'+
    chevron(1,'下一期')+'</div></section>';
}

export function mountTimeline(view,current,show,{session={},prepare=prepareFrame,notify=()=>{}}={}) {
  // Each mode keeps its own paused image. Timers only live as long as this view.
  let interval=session.mode??'annual';
  const saved=session.saved??=new Map();
  const root=view.querySelector('.sat-history');
  const picker=root.querySelector('#overview-photo');
  const slider=root.querySelector('input');
  const yearButtons=[...root.querySelectorAll('[data-year]')];
  const modeButtons=[...root.querySelectorAll('[data-interval]')];
  const arrows=[...root.querySelectorAll('[data-step]')];
  const ticks=root.querySelector('.sat-ticks');
  const play=root.querySelector('.sat-play');
  const caption=view.querySelector('.sat-caption');
  const doc=root.ownerDocument;
  let list,run=null;

  function updateControls() {
    const started=saved.has(interval);
    const fromStart=(!started&&!session.seeked)||current===list.at(-1);
    play.textContent=run?'暂停':'播放';
    play.title=run?'暂停播放':(fromStart?'从头播放':'从当前影像播放')+' · 每景 '+dwellMs/1000+' 秒';
    play.classList.toggle('playing',!!run);
    caption.hidden=!started;
    if(started){
      caption.querySelector('time').textContent=current.date;
      caption.querySelector('span').textContent=(locate(current)+1)+' / '+list.length;
    }
  }
  function pause() {
    if(!run)return;
    clearTimeout(run.timer);
    run=null;
    updateControls();
  }
  // Decode just one frame ahead. Never skip a date if loading is slow, or
  // commit a late image after pause, navigation or a change of mode.
  function queue(index,delay) {
    const active=run;
    const photo=list[index];
    const ready=prepare(photo).catch(()=>null);
    active.timer=setTimeout(async()=>{
      const image=await ready;
      if(run!==active)return;
      if(!image){
        pause();
        notify(photo.date+' 影像加载失败，播放已暂停');
        return;
      }
      // Start the next interval before drawing, so WebGL work does not add to it.
      if(index<list.length-1)queue(index+1,dwellMs);
      saved.set(interval,photo);
      sync(photo,image);
      if(index===list.length-1)pause();
    },delay);
  }
  play.onclick=()=>{
    if(run)return pause();
    run={};
    const index=locate(current);
    if(index===list.length-1 || (index>0&&!saved.has(interval)&&!session.seeked)){
      queue(0,0);
    }else{
      saved.set(interval,current);
      queue(index+1,dwellMs);
    }
    updateControls();
  };
  function seek(photo) {
    pause();
    session.seeked=true;
    if(saved.has(interval))saved.set(interval,photo);
    sync(photo);
  }
  function onVisibilityChange() {
    if(doc.hidden)pause();
  }
  doc.addEventListener('visibilitychange',onVisibilityChange);

  function locate(p) {
    const exact=list.indexOf(p);
    if(exact!==-1||interval==='scene')return exact;
    const year=p.date.slice(0,4);
    if(interval==='quarter')return list.indexOf(sameSeason(p,year));
    // Moving from another mode: pick the nearer of this year's two dates.
    const gap=s=>Math.abs(Date.parse(s.date)-Date.parse(p.date));
    const pair=list.filter(s=>s.date.startsWith(year));
    return list.indexOf(pair.reduce((a,b)=>gap(a)<=gap(b)?a:b));
  }
  function sync(p,image) {
    if(!p)return;
    const i=locate(p);
    slider.value=String(i);
    slider.setAttribute('aria-valuetext',photoLabel(p));
    slider.title=photoLabel(p);
    slider.style.setProperty('--pos', (100*i/(list.length-1))+'%');
    picker.value=p.id;
    arrows[0].disabled=i===0;
    arrows[1].disabled=i===list.length-1;
    yearButtons.forEach(b=>b.setAttribute('aria-pressed',String(p.date.startsWith(b.dataset.year))));
    if(p!==current){current=p;show(p,image);}
    updateControls();
  }
  function setIntervalMode(mode,selected) {
    pause();
    if(mode!==interval)session.seeked=false;
    interval=session.mode=mode;
    const photo=selected??saved.get(mode)??current;
    list=interval==='scene'?ordered:interval==='annual'?annual:stops;
    slider.max=String(list.length-1);
    modeButtons.forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.interval===interval)));
    const pct=i=>100*i/(list.length-1);
    ticks.innerHTML=list.map((p,i)=>{
      const first=i===0||!list[i-1].date.startsWith(p.date.slice(0,4));
      return first||interval!=='scene'?'<i class="'+(first?'mark':'')+'" style="left:'+pct(i)+'%"></i>':'';
    }).join('');
    yearButtons.forEach(b=>{
      const first=list.findIndex(s=>s.date.startsWith(b.dataset.year));
      const count=list.filter(s=>s.date.startsWith(b.dataset.year)).length;
      b.style.left=pct(first+(count-1)/2)+'%';
    });
    if(selected)seek(selected);
    else sync(list[locate(photo)]);
  }
  slider.onpointerdown=picker.onpointerdown=pause;
  picker.onkeydown=pause;
  slider.oninput=()=>seek(list[Number(slider.value)]);
  picker.onchange=()=>{
    const photo=photoFor(picker.value);
    // A manually selected date must remain exact, even on snowy/cloudy days.
    if(list.includes(photo))seek(photo);
    else setIntervalMode('scene',photo);
  };
  arrows.forEach(b=>b.onclick=()=>seek(list[locate(current)+Number(b.dataset.step)]));
  modeButtons.forEach(b=>b.onclick=()=>setIntervalMode(b.dataset.interval));
  yearButtons.forEach(b=>b.onclick=()=>seek(interval==='annual'?
    annual.find(p=>p.date.startsWith(b.dataset.year)):sameSeason(current,b.dataset.year)));
  setIntervalMode(interval);
  return ()=>{
    pause();
    doc.removeEventListener('visibilitychange',onVisibilityChange);
  };
}
