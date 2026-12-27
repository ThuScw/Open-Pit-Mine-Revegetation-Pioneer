import {gridSwitch,drawGrids,drawZones} from './regions.js';
import {mineBasemap, mineImagePoint, photoFor, photoOptions} from './mine-basemap.js';

const {northwest, northeast} = mineBasemap;
const patchColors = {
  increase: ['#6dd4a482', '#adebc4'],
  decrease: ['#ea9a7282', '#f2b28f'],
  unsupported: ['#bbc0ca50', '#c7d5de'],
};

function polygons(geometry) {
  if (!geometry) return [];
  return geometry.type === 'MultiPolygon' ? geometry.coordinates : [geometry.coordinates];
}

export function mountBriefMap(summary, data) {
  const canvas = summary.querySelector('canvas');
  const ctx = canvas.getContext('2d');
  const image = new Image();
  const scaleLabel = summary.querySelector('[data-map-scale]');
  const legend = summary.querySelector('.brief-map-legend');
  const scope = polygons(data.scope.geometry);
  const patches = data.map_patches.map(feature => [patchColors[feature.category], polygons(feature.geometry)]);
  const points = scope.flat(2);
  const center = points.length && [0, 1].map(axis => {
    const values = points.map(point => point[axis]);
    return (Math.min(...values) + Math.max(...values)) / 2;
  });

  let width = 1;
  let height = 1;
  let ratio = 1;
  let zoom = data.local ? 3.5 : 1;
  canvas.style.touchAction = zoom>1 ? 'none' : '';
  let panX = 0;
  let panY = 0;
  let pointer = null;
  let showAnalysis = true;

  const imagePoint = point => mineImagePoint(point, image.naturalWidth, image.naturalHeight);

  function trace(shapes) {
    const path = new Path2D();
    for (const polygon of shapes) for (const ring of polygon) {
      ring.forEach((coordinate, index) => {
        const [x, y] = imagePoint(coordinate);
        if (index) path.lineTo(x, y);
        else path.moveTo(x, y);
      });
      path.closePath();
    }
    return path;
  }

  function draw() {
    ctx.resetTransform();
    ctx.fillStyle = '#0c1a25';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.scale(ratio, ratio);
    if (!image.naturalWidth) return;

    const scale = Math.max(width / image.naturalWidth, height / image.naturalHeight) * zoom;
    const imageWidth = image.naturalWidth * scale;
    const imageHeight = image.naturalHeight * scale;
    const [focusX, focusY] = center ? imagePoint(center) : [image.naturalWidth / 2, image.naturalHeight / 2];
    // Some design outlines extend beyond the east edge of the satellite crop.
    const eastLimit=points.reduce((x,p)=>Math.max(x,imagePoint(p)[0]+5),image.naturalWidth);
    const x = Math.max(width - eastLimit*scale, Math.min(0, width * 0.53 - focusX * scale + panX));
    const y = Math.max(height - imageHeight, Math.min(0, height * 0.64 - focusY * scale + panY));
    ctx.translate(x, y);
    ctx.scale(scale, scale);
    ctx.drawImage(image, 0, 0);
    ctx.fillStyle = '#0a192424';
    ctx.fillRect(0, 0, image.naturalWidth, image.naturalHeight);

    if (showAnalysis) {
      drawZones(ctx,imagePoint,data.settings.zone_id,.85/scale,false);
      const boundary = trace(scope);
      ctx.fillStyle = '#24352d3d';
      ctx.fill(boundary, 'evenodd');
      for (const [colors, rings] of patches) {
        if (!colors) continue;
        const path = trace(rings);
        [ctx.fillStyle, ctx.strokeStyle] = colors;
        ctx.lineWidth = 0.9 / scale;
        ctx.fill(path, 'evenodd');
        ctx.stroke(path);
      }
      ctx.strokeStyle = '#ffe48b';
      ctx.lineWidth = 1.6 / scale;
      ctx.stroke(boundary);
      if(data.local){
        ctx.fillStyle='#62ffd4';
        for(const xy of data.local.points){
          ctx.beginPath();
          ctx.arc(...imagePoint(xy),1.65/scale,0,2*Math.PI);
          ctx.fill();
        }
      }
    }

    drawGrids(ctx,imagePoint,1/scale);
    const metresPerPixel = 111320 * Math.cos(northwest[1] * Math.PI / 180) *
      (northeast[0] - northwest[0]) / imageWidth;
    const metres = [50, 100, 250, 500, 1000].filter(value => value / metresPerPixel <= 78).at(-1) ?? 50;
    scaleLabel.textContent = `约 ${metres} m`;
    scaleLabel.style.setProperty('--scale-width', `${metres / metresPerPixel}px`);
  }

  function zoomBy(factor) {
    zoom = Math.max(1, Math.min(data.local ? 7 : 3.5, zoom * factor));
    canvas.style.touchAction = zoom > 1 ? 'none' : '';
    draw();
  }

  function reset() {
    panX = panY = 0;
    zoom = data.local ? 3.5 : 1;
    canvas.style.touchAction = zoom>1 ? 'none' : '';
    draw();
  }

  const dates = [...data.after,...data.before].filter(day=>photoFor(day));
  const representative = data.local?.comparison.pairs.slice().sort((a,b)=>b.n-a.n).find(p=>photoFor(p.after));
  const analysisPhoto = (representative && photoFor(representative.after)) || data.after.length === 1 && photoFor(data.after[0]) || photoFor(mineBasemap.date);
  const photos = summary.querySelector('[data-photo]');
  photos.innerHTML = photoOptions(analysisPhoto.date, dates);
  const layers = [...summary.querySelectorAll('[data-layer]')];
  for (const layer of layers) layer.onclick = () => {
    showAnalysis = layer.dataset.layer === 'analysis';
    if (showAnalysis && photos.value !== analysisPhoto.id) {
      photos.value = analysisPhoto.id;
      image.src = analysisPhoto.url;
    }
    layers.forEach(item => item.setAttribute('aria-pressed', String(item === layer)));
    legend.classList.toggle('brief-legend-off', !showAnalysis);
    draw();
  };

  summary.querySelector('[data-map="in"]').onclick = () => zoomBy(1.25);
  summary.querySelector('[data-map="out"]').onclick = () => zoomBy(0.8);
  summary.querySelector('[data-map="reset"]').onclick = reset;

  canvas.onpointerdown = event => {
    if (event.button !== 0 || event.pointerType === 'touch' && zoom === 1) return;
    pointer = [event.clientX, event.clientY];
    canvas.setPointerCapture(event.pointerId);
  };
  canvas.onpointermove = event => {
    if (!pointer) return;
    panX += event.clientX - pointer[0];
    panY += event.clientY - pointer[1];
    pointer = [event.clientX, event.clientY];
    draw();
  };
  canvas.onlostpointercapture = () => { pointer = null; };
  canvas.onkeydown = event => {
    const movement = {ArrowLeft: [24, 0], ArrowRight: [-24, 0], ArrowUp: [0, 24], ArrowDown: [0, -24]};
    if (Object.hasOwn(movement, event.key)) {
      const [dx, dy] = movement[event.key];
      panX += dx;
      panY += dy;
      draw();
    } else if (event.key === '+' || event.key === '=') zoomBy(1.25);
    else if (event.key === '-') zoomBy(0.8);
    else if (event.key === '0') reset();
    else return;
    event.preventDefault();
  };

  gridSwitch(summary.querySelector('.brief-grid-bar'),draw);
  const observer = new ResizeObserver(([entry]) => {
    ({width, height} = entry.contentRect);
    if (!width || !height) return;
    ratio = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    draw();
  });
  observer.observe(canvas);
  image.onload = draw;
  photos.onchange = () => {
    const selected = photoFor(photos.value);
    if (selected !== analysisPhoto) layers.find(button=>button.dataset.layer==='satellite').click();
    image.src = selected.url;
  };
  image.src = analysisPhoto.url;

  return () => {
    observer.disconnect();
    image.onload = null;
  };
}
