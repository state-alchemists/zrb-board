import assert from 'node:assert/strict';
import test from 'node:test';

import {
  appStateSignature,
  createBoardCardElement,
  createMarkdownCardElement,
  elementsSignature,
  isBoardCardElement,
  isBoardEmbedLink,
  isMarkdownCardElement,
  isMarkdownEmbedLink,
  measureContentHeight,
  parseRoute,
  partitionFiles,
  planPostSaveSync,
  reconcileElements,
  sceneSignature,
  selectionContext,
  shouldRecordContentHeight,
  slugifyBoardName,
  toggleMarkdownCheckbox,
} from '../frontend/src/helpers.js';

test('elementsSignature ignores viewport and tracks version changes', () => {
  const a = [{ id: 'n1', version: 1, versionNonce: 10, isDeleted: false }];
  const b = [{ id: 'n1', version: 2, versionNonce: 11, isDeleted: false }];
  assert.notEqual(elementsSignature(a), elementsSignature(b));
  assert.equal(elementsSignature([]), '');
});

test('sceneSignature tracks persisted appState settings while ignoring camera scroll/zoom', () => {
  const els = [{ id: 'n1', version: 1, versionNonce: 1, isDeleted: false }];
  const s1 = sceneSignature(els, { viewBackgroundColor: '#ffffff', scrollX: 0, zoom: { value: 1 } });
  const s2 = sceneSignature(els, { viewBackgroundColor: '#ffffff', scrollX: 500, zoom: { value: 2 } });
  const s3 = sceneSignature(els, { viewBackgroundColor: '#f8f9fa', scrollX: 0, gridModeEnabled: true });
  assert.equal(s1, s2);
  assert.notEqual(s1, s3);
  assert.notEqual(appStateSignature({ gridSize: 20 }), appStateSignature({ gridSize: 40 }));
});

test('reconcileElements merges concurrent edits by version and versionNonce', () => {
  const local = [
    { id: 'a', version: 2, versionNonce: 1, x: 10 },
    { id: 'b', version: 1, versionNonce: 5, x: 20 },
    { id: 'local_only', version: 1, versionNonce: 1, x: 30 },
  ];
  const remote = [
    { id: 'a', version: 1, versionNonce: 99, x: 999 },
    { id: 'b', version: 1, versionNonce: 8, x: 200 },
    { id: 'remote_only', version: 1, versionNonce: 1, x: 40 },
  ];
  const merged = Object.fromEntries(reconcileElements(local, remote).map((e) => [e.id, e]));
  assert.equal(merged.a.x, 10);
  assert.equal(merged.b.x, 200);
  assert.equal(merged.local_only.x, 30);
  assert.equal(merged.remote_only.x, 40);
});

test('partitionFiles externalizes only new dataURL images and reuses cached assetIds', () => {
  const files = {
    f1: { id: 'f1', mimeType: 'image/png', dataURL: 'data:image/png;base64,AAA' },
    f2: { id: 'f2', mimeType: 'image/png', dataURL: 'data:image/png;base64,BBB' },
  };
  const cache = { f1: { assetId: 'hash1234', mimeType: 'image/png' } };
  const { toUpload, manifest } = partitionFiles(files, cache);

  assert.equal(toUpload.length, 1);
  assert.equal(toUpload[0].fileId, 'f2');
  assert.equal(manifest.f1.assetId, 'hash1234');
  assert.equal('dataURL' in manifest.f1, false);

  // When elements are supplied, files belonging only to deleted elements are excluded.
  const elements = [
    { id: 'img1', type: 'image', fileId: 'f1', isDeleted: false },
    { id: 'img2', type: 'image', fileId: 'f2', isDeleted: true },
  ];
  const filtered = partitionFiles(files, cache, elements);
  assert.equal(filtered.toUpload.length, 0);
  assert.deepEqual(Object.keys(filtered.manifest), ['f1']);
});

test('selectionContext resolves container ids and recommends snapshots for images/sketches', () => {
  const elements = [
    { id: 'box1', type: 'rectangle', isDeleted: false },
    { id: 'txt1', type: 'text', containerId: 'box1', isDeleted: false },
    { id: 'img1', type: 'image', isDeleted: false },
  ];
  const onText = selectionContext(elements, { txt1: true });
  assert.equal(onText.scope, 'selection');
  assert.deepEqual(onText.targetIds, ['box1']);
  assert.equal(onText.suggestSnapshot, false);

  const onImg = selectionContext(elements, { img1: true });
  assert.equal(onImg.suggestSnapshot, true);

  const whole = selectionContext(elements, {});
  assert.equal(whole.scope, 'board');
  assert.equal(whole.suggestSnapshot, true);
});

test('slugifyBoardName produces safe URL and file slugs', () => {
  assert.equal(slugifyBoardName('Auth Flow (v2)!'), 'auth-flow-v2');
  assert.equal(slugifyBoardName('   ...hello world  '), 'hello-world');
  assert.equal(slugifyBoardName(''), '');
});

test('parseRoute recognizes /b/<name>, /d/<name>, and board list', () => {
  assert.deepEqual(parseRoute('/'), { view: 'list', name: null });
  assert.deepEqual(parseRoute('/b/auth-flow'), { view: 'board', name: 'auth-flow' });
  assert.deepEqual(parseRoute('/d/legacy%20name'), { view: 'board', name: 'legacy name' });
});

test('markdown card helpers create, detect, and toggle GFM checkboxes cleanly', () => {
  const card = createMarkdownCardElement({ id: 'md_1', title: 'Checklist', markdown: '- [ ] A\n- [x] B' });
  assert.equal(isMarkdownCardElement(card), true);
  assert.equal(isMarkdownEmbedLink(card.link), true);
  assert.equal(isMarkdownEmbedLink('https://example.com'), false);
  assert.equal(isMarkdownCardElement({ type: 'rectangle' }), false);

  const sample = [
    '# Tasks',
    '- [ ] First',
    '```markdown',
    '- [ ] Inside code fence (must not toggle)',
    '```',
    '- [x] Second',
  ].join('\n');

  const toggled0 = toggleMarkdownCheckbox(sample, 0);
  assert.ok(toggled0.includes('- [x] First'));
  assert.ok(toggled0.includes('- [ ] Inside code fence'));

  const toggled1 = toggleMarkdownCheckbox(sample, 1);
  assert.ok(toggled1.includes('- [ ] First'));
  assert.ok(toggled1.includes('- [ ] Second'));
});

test('planPostSaveSync applies server-transformed elements when no local edits occurred', () => {
  const appState = { viewBackgroundColor: '#ffffff', gridModeEnabled: false };
  const sent = [
    { id: 'left', version: 1, versionNonce: 1, isDeleted: false },
    { id: 'right', version: 2, versionNonce: 2, isDeleted: false },
    { id: 'arrow', version: 1, versionNonce: 3, isDeleted: false },
  ];
  const saved = [
    sent[0],
    sent[1],
    { id: 'arrow', version: 2, versionNonce: 99, isDeleted: false },
  ];

  const plan = planPostSaveSync({
    sentElements: sent,
    sentAppState: appState,
    savedElements: saved,
    currentElements: sent,
    currentAppState: appState,
  });

  assert.equal(plan.applyElements, saved);
  assert.equal(plan.adoptRev, true);
  assert.equal(plan.needsFollowUpSave, false);
  assert.equal(plan.nextSig, sceneSignature(saved, appState));
});

test('planPostSaveSync avoids redundant updateScene when server elements match sent', () => {
  const appState = { viewBackgroundColor: '#ffffff', gridModeEnabled: false };
  const sent = [{ id: 'box', version: 1, versionNonce: 10, isDeleted: false }];

  const plan = planPostSaveSync({
    sentElements: sent,
    sentAppState: appState,
    savedElements: [{ ...sent[0] }],
    currentElements: sent,
    currentAppState: appState,
  });

  assert.equal(plan.applyElements, null);
  assert.equal(plan.adoptRev, true);
  assert.equal(plan.needsFollowUpSave, false);
  assert.equal(plan.nextSig, sceneSignature(sent, appState));
});

test('planPostSaveSync retains local edits made during save and schedules a follow-up save', () => {
  const appState = { viewBackgroundColor: '#ffffff', gridModeEnabled: false };
  const sent = [
    { id: 'left', version: 1, versionNonce: 1, isDeleted: false },
    { id: 'arrow', version: 1, versionNonce: 3, isDeleted: false },
  ];
  const savedReanchored = [
    sent[0],
    { id: 'arrow', version: 2, versionNonce: 99, isDeleted: false },
  ];
  const newerLocal = [
    { id: 'left', version: 2, versionNonce: 42, isDeleted: false },
    sent[1],
  ];

  // When server also changed elements, do not overwrite local edits or advance rev past unapplied server state.
  const conflictPlan = planPostSaveSync({
    sentElements: sent,
    sentAppState: appState,
    savedElements: savedReanchored,
    currentElements: newerLocal,
    currentAppState: appState,
  });
  assert.equal(conflictPlan.applyElements, null);
  assert.equal(conflictPlan.adoptRev, false);
  assert.equal(conflictPlan.needsFollowUpSave, true);

  // When server did not change elements, advance rev and follow up to save newer local edits.
  const cleanPlan = planPostSaveSync({
    sentElements: sent,
    sentAppState: appState,
    savedElements: sent,
    currentElements: newerLocal,
    currentAppState: appState,
  });
  assert.equal(cleanPlan.applyElements, null);
  assert.equal(cleanPlan.adoptRev, true);
  assert.equal(cleanPlan.needsFollowUpSave, true);

  // Local appState edits (e.g. toggling grid) during save also trigger a follow-up save.
  const appStatePlan = planPostSaveSync({
    sentElements: sent,
    sentAppState: appState,
    savedElements: sent,
    currentElements: sent,
    currentAppState: { ...appState, gridModeEnabled: true },
  });
  assert.equal(appStatePlan.applyElements, null);
  assert.equal(appStatePlan.needsFollowUpSave, true);
});

test('planPostSaveSync settles cleanly if SSE already applied the saved elements', () => {
  const appState = { viewBackgroundColor: '#ffffff', gridModeEnabled: false };
  const sent = [{ id: 'arrow', version: 1, versionNonce: 3, isDeleted: false }];
  const saved = [{ id: 'arrow', version: 2, versionNonce: 99, isDeleted: false }];

  const plan = planPostSaveSync({
    sentElements: sent,
    sentAppState: appState,
    savedElements: saved,
    currentElements: saved,
    currentAppState: appState,
  });

  assert.equal(plan.applyElements, null);
  assert.equal(plan.adoptRev, true);
  assert.equal(plan.needsFollowUpSave, false);
  assert.equal(plan.nextSig, sceneSignature(saved, appState));
});

test('isBoardCardElement recognises a board card by kind or by link', () => {
  const card = createBoardCardElement({ board: 'sub', title: 'Sub' });
  assert.equal(isBoardCardElement(card), true);
  assert.equal(isBoardCardElement(createMarkdownCardElement({})), false);
  assert.equal(isBoardCardElement({ type: 'embeddable', link: 'https://zrb-board.local/board' }), true);
  assert.equal(isBoardCardElement(null), false);
  assert.equal(isBoardEmbedLink('https://zrb-board.local/board'), true);
  assert.equal(isBoardEmbedLink('https://zrb-board.local/markdown'), false);
  assert.equal(isBoardEmbedLink(42), false);
});

test('createBoardCardElement keeps the target name and never opens anything', () => {
  const card = createBoardCardElement({ board: 'goodbye-umg', title: 'Goodbye UMG' });
  assert.equal(card.type, 'embeddable');
  assert.equal(card.customData.kind, 'board');
  assert.equal(card.customData.board, 'goodbye-umg');
  assert.equal(card.customData.title, 'Goodbye UMG');
  assert.equal(card.link, 'https://zrb-board.local/board');
  assert.equal(card.isDeleted, false);
});

// --- board list: colour, filtering, zoom-collapse -------------------------

import {
  COLLAPSE_BELOW,
  collapseBucket,
  collapsedTitleFit,
  matchesBoardQuery,
  relativeLuminance,
  tilePalette,
} from '../frontend/src/helpers.js';

test('tilePalette paints the tile in the board canvas colour', () => {
  assert.deepEqual(tilePalette('#C5F6FA'), { background: '#c5f6fa', dark: false });
  assert.deepEqual(tilePalette('#ffffff'), { background: '#ffffff', dark: false });
  assert.deepEqual(tilePalette('#1e1e24'), { background: '#1e1e24', dark: true });
});

test('tilePalette treats a missing or unreadable colour as white', () => {
  assert.deepEqual(tilePalette(''), { background: '#ffffff', dark: false });
  assert.deepEqual(tilePalette('transparent'), { background: '#ffffff', dark: false });
  assert.deepEqual(tilePalette(undefined), { background: '#ffffff', dark: false });
  assert.equal(tilePalette('#fff').background, '#ffffff');
  assert.equal(tilePalette('#123').background, '#112233');
});

test('relativeLuminance orders white above grey above black', () => {
  assert.equal(relativeLuminance('#ffffff'), 1);
  assert.equal(relativeLuminance('#000000'), 0);
  assert.ok(relativeLuminance('#808080') > 0.1 && relativeLuminance('#808080') < 0.5);
});

test('matchesBoardQuery reads the title, the name and the frame titles', () => {
  const board = { name: 'umg-maps', title: 'UMG Maps', frames: ['Card payments', 'Wire formats'] };
  assert.equal(matchesBoardQuery(board, ''), true);
  assert.equal(matchesBoardQuery(board, '  '), true);
  assert.equal(matchesBoardQuery(board, 'umg'), true);
  assert.equal(matchesBoardQuery(board, 'MAPS'), true);
  assert.equal(matchesBoardQuery(board, 'wire'), true);
  assert.equal(matchesBoardQuery(board, 'card'), true);
  assert.equal(matchesBoardQuery(board, 'nothing here'), false);
  assert.equal(matchesBoardQuery({ name: 'x' }, 'x'), true);
});

test('collapseBucket is null while the bodies are worth drawing', () => {
  assert.equal(collapseBucket(1), null);
  assert.equal(collapseBucket(COLLAPSE_BELOW), null);
  assert.equal(collapseBucket(0.9), null);
  assert.equal(collapseBucket(undefined), null);
  assert.equal(collapseBucket('nonsense'), null);
});

test('collapseBucket takes the threshold from its second argument', () => {
  // The board's own default is a title below 60% zoom.
  assert.equal(collapseBucket(0.5), 0.5);
  // A looser threshold keeps drawing bodies further out.
  assert.equal(collapseBucket(0.5, 0.4), null);
  assert.equal(collapseBucket(0.31, 0.4), 0.32);
  // A threshold that cannot be a zoom falls back to the default rather than
  // hiding every card body.
  assert.equal(collapseBucket(0.5, 0), 0.5);
  assert.equal(collapseBucket(0.5, 'nonsense'), 0.5);
  assert.equal(collapseBucket(0.5, undefined), 0.5);
});

test('collapseBucket quantises a zoomed-out camera to steps of 0.02', () => {
  assert.equal(collapseBucket(0.34), 0.34);
  assert.equal(collapseBucket(0.331), 0.34);
  assert.equal(collapseBucket(0.329), 0.32);
  assert.equal(collapseBucket(0.18), 0.18);
  // Two wheel ticks inside one step wake nobody.
  assert.equal(collapseBucket(0.181), collapseBucket(0.184));
  assert.equal(collapseBucket(0.001), 0.02);
});

test('collapsedTitleFit keeps the title between nine and eighteen pixels', () => {
  assert.equal(collapsedTitleFit(640, 0.34).px, 18);
  assert.ok(Math.abs(collapsedTitleFit(640, 0.18).px - 12.8) < 1e-9);
  assert.equal(collapsedTitleFit(120, 0.1).px, 9);
  // A short card sizes its title by its height, so the last line is not clipped.
  assert.ok(collapsedTitleFit(320, 0.34, 140).px < collapsedTitleFit(320, 0.34).px);
  assert.ok(Math.abs(collapsedTitleFit(320, 0.34, 140).px - 9.52) < 1e-9);
  // A missing width or bucket falls back rather than dividing by zero.
  assert.ok(Number.isFinite(collapsedTitleFit(undefined, 0.2).px));
  assert.ok(Number.isFinite(collapsedTitleFit(640, 0).px));
});

test('collapsedTitleFit gives a short card only the lines it has room for', () => {
  // 192 x 30 on screen: two lines of nine pixels (and padding) fit, a third would be cut.
  assert.deepEqual(collapsedTitleFit(640, 0.3, 100), { px: 9, lines: 2 });
  // A wide, short heading card — 1008 x 104 at 20% — keeps one readable line: its
  // padding follows the title, not the card's width, so it does not eat the height.
  assert.deepEqual(collapsedTitleFit(1008, 0.2, 104), { px: 9, lines: 1 });
  // A tall card gets as many lines as its height holds (capped at six); an
  // unknown height does not limit it.
  assert.equal(collapsedTitleFit(640, 0.34, 400).lines, 5);
  assert.equal(collapsedTitleFit(640, 0.34, 1000).lines, 6);
  assert.equal(collapsedTitleFit(640, 0.34).lines, 6);
});

test('collapsedTitleFit shrinks the font before it clips a line, then drops the title', () => {
  // 128 x 12 on screen: nine pixels plus padding would overflow, so the font shrinks.
  const squeezed = collapsedTitleFit(640, 0.2, 60);
  assert.ok(squeezed.px < 9 && squeezed.px >= 5);
  assert.equal(squeezed.lines, 1);
  assert.ok(squeezed.px * (1.16 + 2 * 0.35) <= 60 * 0.2 + 1e-9);
  // 30 x 4 on screen: nothing legible fits, so there is no title at all.
  assert.deepEqual(collapsedTitleFit(300, 0.1, 40), { px: 0, lines: 0 });
});

test('measureContentHeight adds the card chrome to the prose and rounds', () => {
  assert.equal(
    measureContentHeight({
      headerHeight: 38,
      bodyPaddingY: 24,
      proseHeight: 877.6,
      renderedWidth: 460,
      sceneWidth: 460,
    }),
    940,
  );
});

test('measureContentHeight divides out the zoom when the card is sized in screen pixels', () => {
  // Same card measured at 50% zoom: every layout px is two scene units.
  assert.equal(
    measureContentHeight({
      headerHeight: 19,
      bodyPaddingY: 12,
      proseHeight: 100,
      renderedWidth: 230,
      sceneWidth: 460,
    }),
    262,
  );
});

test('measureContentHeight refuses measurements it cannot trust', () => {
  const ok = { headerHeight: 38, bodyPaddingY: 24, proseHeight: 100, renderedWidth: 400, sceneWidth: 400 };
  assert.equal(measureContentHeight({ ...ok, proseHeight: NaN }), null);
  assert.equal(measureContentHeight({ ...ok, headerHeight: -1 }), null);
  assert.equal(measureContentHeight({ headerHeight: 0, bodyPaddingY: 0, proseHeight: 0 }), null);
  // An unknown width leaves the layout px as they are.
  assert.equal(measureContentHeight({ ...ok, renderedWidth: 0 }), 162);
});

test('shouldRecordContentHeight records a first value and moves past the tolerance only', () => {
  assert.equal(shouldRecordContentHeight(undefined, 500), true);
  assert.equal(shouldRecordContentHeight(null, 500), true);
  assert.equal(shouldRecordContentHeight(500, 500), false);
  assert.equal(shouldRecordContentHeight(500, 502), false);
  assert.equal(shouldRecordContentHeight(500, 498), false);
  assert.equal(shouldRecordContentHeight(500, 503), true);
  assert.equal(shouldRecordContentHeight(500, 400), true);
  assert.equal(shouldRecordContentHeight(500, NaN), false);
  assert.equal(shouldRecordContentHeight(500, 0), false);
});
