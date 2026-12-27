import {mapDate, imagery} from './imagery.js';

export const mineBasemap = {
  date: mapDate,
  url: '/assets/mine_truecolour.png',
  northwest: [123.839777, 41.860781],
  northeast: [123.920492, 41.860163],
  southwest: [123.839374, 41.829981],
};

// Invert the same three-corner transform used for the field survey canvas.
export function mineImagePoint([longitude, latitude], width, height) {
  const {northwest, northeast, southwest} = mineBasemap;
  const dx = longitude - northwest[0], dy = latitude - northwest[1];
  const a = northeast[0] - northwest[0], b = southwest[0] - northwest[0];
  const c = northeast[1] - northwest[1], d = southwest[1] - northwest[1];
  return [(d * dx - b * dy) / (a * d - b * c) * width,
    (a * dy - c * dx) / (a * d - b * c) * height];
}

export function drawMineBasemap(ctx, image, project) {
  const [nw, ne, sw] = [mineBasemap.northwest, mineBasemap.northeast, mineBasemap.southwest].map(project);
  ctx.save();
  ctx.setTransform(
    (ne[0] - nw[0]) / image.naturalWidth, (ne[1] - nw[1]) / image.naturalWidth,
    (sw[0] - nw[0]) / image.naturalHeight, (sw[1] - nw[1]) / image.naturalHeight, nw[0], nw[1],
  );
  ctx.drawImage(image, 0, 0);
  ctx.restore();
}

const byId = new Map(imagery.map(item=>[item.id,item]));
export const photoFor = date => byId.get(date) ?? imagery.find(item=>item.date===date);
export const recentPhoto = imagery.find(item => item.cloud < 5) || imagery[0];
export function photoLabel(photo) {
  const tags = photo.date===photo.id?[]:[photo.satellite];
  if (photo === imagery[0]) tags.push('最新');
  if (photo.date === mapDate) tags.push('秋季对照');
  if (photo.snow > 5) tags.push('积雪');
  if (photo.cloud >= 5) tags.push('云影 ' + Math.round(photo.cloud) + '%');
  return [photo.date, ...tags].join(' · ');
}

export function photoOptions(selected, pair=[]) {
  const priority = [...new Set([...pair, imagery[0].date, recentPhoto.date, '2026-11-23', mapDate, '2026-08-20', '2026-05-12'])];
  const groups = new Map([['重点日期', priority.map(photoFor).filter(Boolean)]]);
  for (const item of imagery) {
    if (priority.some(date=>photoFor(date)===item)) continue;
    const month = item.date.slice(0,4)+' 年';
    if (!groups.has(month)) groups.set(month, []);
    groups.get(month).push(item);
  }
  return [...groups].map(([title,items]) => '<optgroup label="'+title+'">'+items.map(item =>
    '<option value="'+item.id+'"'+(photoFor(selected)===item?' selected':'')+'>'+photoLabel(item)+'</option>'
  ).join('')+'</optgroup>').join('');
}
