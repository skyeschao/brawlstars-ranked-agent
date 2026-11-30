// Scores web/assets/voice.js against recorded recogniser transcripts (see gen.py). No network needed.
//   node tools/voice_eval/check.js [train|holdout|fresh|all] [--misses]
const fs = require('fs');
const path = require('path');
const voice = require(path.join(__dirname, '../../web/assets/voice.js'));

const names = require('./names.json');
const brawlers = names.brawlers.map(label => ({ label }));
const maps = names.maps.map(name => ({ name }));
const FILES = { train: 'transcripts.json', holdout: 'holdout.json', fresh: 'fresh.json' };
const fmt = c => c.type === 'map' ? `map ${c.map.name}` : c.type === 'first' ? `first ${c.side}`
  : c.type === 'add' ? `add ${c.side} ${c.brawler.label}` : c.type === 'remove' ? `remove ${c.brawler.label}` : c.type;
const showMisses = process.argv.includes('--misses');
const which = process.argv.slice(2).find(a => !a.startsWith('--')) || 'all';

for (const set of which === 'all' ? Object.keys(FILES) : [which]) {
  const rows = require('./' + FILES[set]).filter(r => r.alts && r.alts.length);
  let ok = 0, sideLeft = 0;
  for (const r of rows) {
    const got = voice.best(r.alts, brawlers, maps).commands.map(fmt);
    if (JSON.stringify(got) === JSON.stringify(r.expect)) { ok++; continue; }
    // Right brawler with no side word heard: the page then uses draft order, which is often still right.
    const loose = a => a.map(s => s.replace(/^add (null|bans|ours|enemies) /, 'add '));
    if (JSON.stringify(loose(got)) === JSON.stringify(loose(r.expect))) sideLeft++;
    if (showMisses) console.log(`${r.text}  [${r.voice}]\n   heard: ${JSON.stringify(r.alts)}\n   got:   ${JSON.stringify(got)}`);
  }
  console.log(`${set}: ${ok}/${rows.length} correct (${(100 * ok / rows.length).toFixed(1)}%), `
    + `${sideLeft} more with the right name but the side left to draft order`);
}

// Chatter should never change the draft.
const chatter = fs.readFileSync(path.join(__dirname, 'chatter.txt'), 'utf8').split('|').map(s => s.trim()).filter(Boolean);
const noisy = chatter.filter(t => voice.parse(t, brawlers, maps).commands.length);
console.log(`chatter: ${noisy.length}/${chatter.length} lines produced commands${noisy.length ? ': ' + noisy.join(' | ') : ''}`);
