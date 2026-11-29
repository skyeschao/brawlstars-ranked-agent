// Run with: node tests/voice_test.js (pytest runs it via tests/test_voice.py).
const assert = require('assert');
const voice = require('../web/assets/voice.js');

const brawlers = ['8-Bit', 'Bea', 'Belle', 'Bonnie', 'Brock', 'Bull', 'Buzz', 'Byron', 'Chuck', 'Colt', 'Edgar', 'El Primo', 'Gus',
  'Jae-Yong', 'Kenji', 'Larry & Lawrie', 'Mico', 'Mortis', 'Mr. P', 'Nori', 'Pierce', 'Piper', 'R-T', 'Sandy', 'Starr Nova', 'Vince']
  .map(label => ({ label, name: label.toUpperCase() }));
const maps = ['Hard Rock Mine', "Belle's Rock", 'Out in the Open', 'Hideout', 'Gem Fort'].map(name => ({ name }));

const parse = text => voice.parse(text, brawlers, maps).commands.map(c =>
  [c.type, c.side, c.brawler && c.brawler.label, c.map && c.map.name].filter(x => x !== undefined).join(' '));

const cases = {
  'ban Mortis, Edgar and Kenji': ['add bans Mortis', 'add bans Edgar', 'add bans Kenji'],
  'Mortis and Edgar are banned': ['add bans Mortis', 'add bans Edgar'],
  'ban mortis we pick gus they pick piper and byron':
    ['add bans Mortis', 'add ours Gus', 'add enemies Piper', 'add enemies Byron'],
  'Gus for us': ['add ours Gus'],
  'the other team took Piper': ['add enemies Piper'],
  "they're first pick": ['first enemies'],
  'we first pick Gus': ['first ours', 'add ours Gus'],
  'Sandy': ['add  Sandy'],
  // Spoken forms and misspellings.
  'mister p and eight bit': ['add  Mr. P', 'add  8-Bit'],
  'ban ape': ['add bans 8-Bit'],
  // "ban" misheard as "Ben" (an enemy-first-pick draft then spread these over both teams).
  'Ben 8-bit Miko Chuck Pierce and Nori”':
    ['add bans 8-Bit', 'add bans Mico', 'add bans Chuck', 'add bans Pierce', 'add bans Nori'],
  // "I banned Vince" heard as "I been Vince".
  'I been Vince': ['add bans Vince'],
  'they have been picking Piper': ['add enemies Piper'],
  'we pick a bit': ['add ours 8-Bit'],
  'eight bet': ['add  8-Bit'],
  'more this': ['add  Mortis'],
  'gas': ['add  Gus'],
  'jay young': ['add  Jae-Yong'],
  'larry and lawrie': ['add  Larry & Lawrie'],
  'star nova': ['add  Starr Nova'],
  'r t': ['add  R-T'],
  // Maps, including names with command words or brawler names in them.
  'map hard rock mine': ['map Hard Rock Mine'],
  'Hard Rock Mine': ['map Hard Rock Mine'],
  'bells rock': ["map Belle's Rock"],
  'out in the open': ['map Out in the Open'],
  'map hide out': ['map Hideout'],
  'undo': ['undo'],
  'remove gus': ['remove Gus'],
  'new draft': ['reset'],
};
for (const [text, expected] of Object.entries(cases)) assert.deepStrictEqual(parse(text), expected, text);

// Short words aren't fuzzy-matched to names.
assert.deepStrictEqual(parse('okay so yeah'), []);
assert.deepStrictEqual(voice.parse('blah ban crow', brawlers, maps).unknown, ['blah', 'crow']);

// The alternative that reads most like a draft command wins.
assert.strictEqual(voice.best(['bam more tea', 'ban mortis'], brawlers, maps).text, 'ban mortis');

// Browser engine: on-device recognition with boosted names when Chrome has (or is fetching) the speech pack.
(async () => {
  const made = [], calls = [];
  let status = 'available';
  class FakeSR {
    constructor() { made.push(this); }
    start() { calls.push(['start', this.processLocally === true]); }
    stop() { this.onend(); }
    static available() { return Promise.resolve(status); }
    static install() { calls.push(['install']); return Promise.resolve(true); }
  }
  globalThis.SpeechRecognition = FakeSR;
  globalThis.SpeechRecognitionPhrase = class { constructor(phrase, boost) { Object.assign(this, { phrase, boost }); } };
  const handlers = { onResult() {}, onInterim() {}, onState() {}, onError(m) { throw new Error(m); } };

  let engine = voice.browserEngine(handlers, ['Mico', 'Nori']);
  await engine.start();
  assert.strictEqual(engine.local, true);
  assert.deepStrictEqual(made[0].phrases.map(p => p.phrase), ['Mico', 'Nori']);
  // Chrome refusing on-device recognition falls back to the cloud recogniser and keeps listening.
  made[0].onerror({ error: 'phrases-not-supported' });
  made[0].onend();
  assert.strictEqual(engine.local, false);
  assert.deepStrictEqual(calls.at(-1), ['start', false]);

  // Pack not downloaded yet: the mic waits for the one-time download, then listens on the device.
  status = 'downloadable'; made.length = 0; calls.length = 0;
  const notices = [];
  engine = voice.browserEngine({ ...handlers, onNotice: m => notices.push(m) }, ['Mico']);
  await engine.start();
  assert.deepStrictEqual(calls, [['install'], ['start', true]]);
  assert.strictEqual(notices.length, 1);

  // A failed download falls back to the cloud recogniser; the next start retries the download.
  FakeSR.install = () => { calls.push(['install']); return Promise.resolve(false); };
  calls.length = 0;
  engine = voice.browserEngine(handlers, ['Mico']);
  await engine.start();
  assert.deepStrictEqual(calls, [['install'], ['start', false]]);
  engine.stop();
  await engine.start();
  assert.deepStrictEqual(calls.slice(2), [['install'], ['start', false]]);

  // The page's first click starts the download without waiting.
  calls.length = 0;
  assert.strictEqual(await voice.prepareLocal(), false);
  assert.deepStrictEqual(calls, [['install']]);

  // Slow download: listen right away, then switch to on-device mid-session when it finishes.
  let finish;
  FakeSR.install = () => { calls.push(['install']); return new Promise(r => { finish = r; }); };
  calls.length = 0;
  const states = [];
  engine = voice.browserEngine({ ...handlers, onState: s => states.push([s, engine.local, engine.pending]) }, ['Mico'], 20);
  await engine.start();
  assert.deepStrictEqual(calls, [['install'], ['start', false]]);
  assert.deepStrictEqual(states.at(-1), [true, false, true]);
  finish(true);
  await new Promise(r => setTimeout(r, 0));
  assert.deepStrictEqual(calls.at(-1), ['start', true]);
  assert.deepStrictEqual(states.at(-1), [true, true, false]);
  console.log('voice engine ok');
})().catch(e => { console.error(e); process.exit(1); });

console.log('voice parser ok');
