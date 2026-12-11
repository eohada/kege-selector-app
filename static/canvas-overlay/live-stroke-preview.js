(function exposeLiveStrokePreview(root, createApi) {
  const api = createApi();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) root.BooStudyLiveStrokePreview = api;
}(typeof globalThis !== 'undefined' ? globalThis : this, function createLiveStrokePreviewApi() {
  function normalizePoints(points) {
    if (!Array.isArray(points)) return [];
    return points.flatMap((point) => {
      const x = Number(point?.x);
      const y = Number(point?.y);
      return Number.isFinite(x) && Number.isFinite(y) ? [{ x, y }] : [];
    });
  }

  function applyPacket(preview, payload) {
    if (!preview || typeof preview !== 'object') throw new TypeError('Live stroke preview is required');
    const sequence = Number(payload?.seq ?? 0);
    const hasSequence = Number.isSafeInteger(sequence) && sequence >= 0;
    const phase = String(payload?.phase || '');
    if (hasSequence && sequence > 0 && sequence <= Number(preview.lastSeq ?? -1)
      && phase !== 'end' && phase !== 'start') {
      return { accepted: false, sequence_gap: false };
    }

    const hasCompleteStroke = Array.isArray(payload?.stroke?.points) && payload.stroke.points.length > 0;
    const points = normalizePoints(hasCompleteStroke ? payload.stroke.points : payload?.points);
    let sequenceGap = false;
    if (hasCompleteStroke) {
      preview.points = points;
      preview.breakBeforeIndexes = [];
    } else if (points.length) {
      const lastSequence = Number(preview.lastSeq ?? -1);
      sequenceGap = hasSequence && lastSequence >= 0 && sequence > lastSequence + 1;
      if (sequenceGap && preview.points.length) {
        if (!Array.isArray(preview.breakBeforeIndexes)) preview.breakBeforeIndexes = [];
        preview.breakBeforeIndexes.push(preview.points.length);
      }
      preview.points.push(...points);
    }
    if (hasSequence) preview.lastSeq = sequence;
    else if (phase === 'start') preview.lastSeq = 0;
    return { accepted: true, sequence_gap: sequenceGap };
  }

  function segmentRanges(points, breakBeforeIndexes) {
    if (!Array.isArray(points) || points.length === 0) return [];
    const boundaries = [...new Set((Array.isArray(breakBeforeIndexes) ? breakBeforeIndexes : [])
      .filter((index) => Number.isInteger(index) && index > 0 && index < points.length))]
      .sort((left, right) => left - right);
    const ranges = [];
    let start = 0;
    for (const boundary of boundaries) {
      ranges.push([start, boundary]);
      start = boundary;
    }
    ranges.push([start, points.length]);
    return ranges;
  }

  return { applyPacket, segmentRanges };
}));
