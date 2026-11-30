// Run with: node tests/voice_test.js (pytest runs it via tests/test_voice.py).
const assert = require('assert');
const voice = require('../web/assets/voice.js');

const brawlers = ['8-Bit', 'Bea', 'Belle', 'Bonnie', 'Brock', 'Bull', 'Buzz', 'Byron', 'Chuck', 'Colette', 'Colt', 'Edgar', 'El Primo', 'Gus',
  'Jae-Yong', 'Kenji', 'Larry & Lawrie', 'Lola', 'Mico', 'Mortis', 'Mr. P', 'Najia', 'Nori', 'Pierce', 'Piper', 'R-T', 'Sandy', 'Starr Nova', 'Vince',
  'Bo', 'Meg', 'Finx', 'Surge', 'Mandy', 'Spike', 'Stu', 'Meeple', 'Lou', 'Emz']
  .map(label => ({ label, name: label.toUpperCase() }));
const maps = ['Hard Rock Mine', "Belle's Rock", 'Out in the Open', 'Hideout', 'Gem Fort', 'Triple Dribble', 'Layer Cake'].map(name => ({ name }));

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
  'benefits': ['add bans Vince'],
  // Emz heard as "M's".
  "ban M's": ['add bans Emz'],
  "they pick M's": ['add enemies Emz'],
  "we pick Em's": ['add ours Emz'],
  "ban M's and Colt": ['add bans Emz', 'add bans Colt'],
  'benefit and Colt': ['add bans Vince', 'add bans Colt'],
  // "we banned 8-Bit" heard as "we've been a bit"; "been" always means ban.
  "I\u201c we've been a bit": ['add bans 8-Bit'],
  'we have been Mortis and Edgar': ['add bans Mortis', 'add bans Edgar'],
  // "We banned Najia" heard as "banded Naja"; Najia's common mishearings; "B" is Bea.
  '\u201c We banded Naja\u201d': ['add bans Najia'],
  'they pick Naija': ['add enemies Najia'],
  'we pick ninja': ['add ours Najia'],
  'we pick Nadia': ['add ours Najia'],
  'they have B': ['add enemies Bea'],
  'ban B.': ['add bans Bea'],
  'we pick a bit': ['add ours 8-Bit'],
  'eight bet': ['add  8-Bit'],
  'more this': ['add  Mortis'],
  'gas': ['add  Gus'],
  // Colt heard as "cult".
  'they pick cult': ['add enemies Colt'],
  'ban cult': ['add bans Colt'],
  // "they pick Colette" heard as "they pickle" or "typical".
  'they pickle': ['add enemies Colette'],
  'typical': ['add enemies Colette'],
  'we pickle': ['add ours Colette'],
  'ban Collette': ['add bans Colette'],
  // Lola heard as "Lula".
  'we pick Lula': ['add ours Lola'],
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
  // Gem Fort heard as "gym fort" or "Jim Fort".
  'gym fort': ['map Gem Fort'],
  // "ban Lou" run together, heard as "blue", or as a longer name.
  'Band Lou': ['add bans Lou'],
  'Bandlou': ['add bans Lou'],
  'banlu and mortis': ['add bans Lou', 'add bans Mortis'],
  'band blue': ['add bans Lou'],
  'ban Louie': ['add bans Lou'],
  'we pick bandit': [],
  'blue pick Gus': ['add ours Gus'],
  'Jim Fort': ['map Gem Fort'],
  'map jim ford': ['map Gem Fort'],
  'bamboo': [],
  'bandbo': ['add bans Bo'],
  // Command words as speech recognition returns them (found with tools/voice_eval).
  'play pick Gus': ['add enemies Gus'],
  'depict Piper': ['add enemies Piper'],
  'repeat Mortis': ['add ours Mortis'],
  'we speak Mandy': ['add ours Mandy'],
  'we picked us': ['add ours Gus'],
  'then Mortis': ['add bans Mortis'],
  'we pick Gus then Piper': ['add ours Gus', 'add ours Piper'],
  'van Morrison and Edgar': ['add bans Mortis', 'add bans Edgar'],
  "Stewie's banned": ['add bans Stu'],
  'we have start over': ['add ours Starr Nova'],
  'start over': ['reset'],
  'map triple trouble': ['map Triple Dribble'],
  'map Ida': ['map Hideout'],
  'Ida': [],
  // Everyday-word aliases only count next to a command word.
  'make for us': ['add ours Meg'],
  'they took ball': ['add enemies Bull'],
  'thanks for them': ['add enemies Finx'],
  'make sure you stay back': [],
  'thanks': [],
  "I'm not sure": [],
  'one more game': [],
  'we are low on time': [],
  'the dog is barking': [],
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
// ...but a first guess that fully parses beats a later one with an extra stray name.
assert.strictEqual(voice.best(['map layer cake', 'maple layer cake'], brawlers, maps).text, 'map layer cake');

console.log('voice parser ok');
