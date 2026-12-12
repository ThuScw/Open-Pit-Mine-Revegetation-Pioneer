export const mineBasemap = {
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
