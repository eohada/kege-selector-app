#!/usr/bin/env node
'use strict';

const assert = require('node:assert/strict');
const { applyPacket, segmentRanges } = require('../static/canvas-overlay/live-stroke-preview.js');

const preview = { points: [], breakBeforeIndexes: [], lastSeq: -1 };
assert.deepEqual(applyPacket(preview, { phase: 'start', seq: 0, points: [{ x: 0, y: 0 }] }), {
  accepted: true,
  sequence_gap: false,
});
assert.deepEqual(applyPacket(preview, { phase: 'move', seq: 1, points: [{ x: 20, y: 0 }] }), {
  accepted: true,
  sequence_gap: false,
});
assert.deepEqual(applyPacket(preview, { phase: 'move', seq: 3, points: [{ x: 20, y: 20 }] }), {
  accepted: true,
  sequence_gap: true,
});
assert.deepEqual(preview.breakBeforeIndexes, [2]);
assert.deepEqual(segmentRanges(preview.points, preview.breakBeforeIndexes), [[0, 2], [2, 3]]);

assert.deepEqual(applyPacket(preview, { phase: 'move', seq: 2, points: [{ x: 10, y: 10 }] }), {
  accepted: false,
  sequence_gap: false,
});
assert.deepEqual(preview.points, [{ x: 0, y: 0 }, { x: 20, y: 0 }, { x: 20, y: 20 }]);

assert.deepEqual(applyPacket(preview, {
  phase: 'end',
  seq: 4,
  points: [],
  stroke: { points: [{ x: 0, y: 0 }, { x: 20, y: 0 }, { x: 18, y: 5 }, { x: 12, y: 12 }, { x: 20, y: 20 }] },
}), { accepted: true, sequence_gap: false });
assert.deepEqual(preview.breakBeforeIndexes, []);
assert.deepEqual(segmentRanges(preview.points, preview.breakBeforeIndexes), [[0, 5]]);
process.stdout.write(`${JSON.stringify({ sequence_gap_segments: [[0, 2], [2, 3]], stale_packet_ignored: true, authoritative_end_restores_full_path: true })}\n`);
