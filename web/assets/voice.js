// Voice draft input: turns speech like "ban Mortis and Edgar, we pick Gus, they have Piper" into draft commands.
// parse() is pure (tested with node); the engines wrap the browser's speech recognition or Azure Speech.
(function (root) {
  'use strict';

  const norm = s => s.toLowerCase().replace(/[^a-z0-9]/g, '');

  const SIDE_WORDS = {
    bans: ['ban', 'bans', 'banned', 'banning', 'band', 'bands', 'ben', 'bens', 'bin', 'bann', 'bahn', 'bend', 'banz',
      'been', 'bent', 'bane', 'bang', 'banged'],
    ours: ['we', 'our', 'ours', 'us', 'i', 'my', 'me', 'mine', 'blue'],
    enemies: ['they', 'their', 'theirs', 'them', 'enemy', 'enemies', 'enemys', 'opponent', 'opponents', 'opposing', 'other', 'red'],
  };
  const SIDE_OF = {};
  for (const [side, words] of Object.entries(SIDE_WORDS)) for (const w of words) SIDE_OF[w] = side;
  const REMOVE_WORDS = new Set(['remove', 'delete', 'unpick', 'unban', 'drop', 'minus']);
  const MAP_WORDS = new Set(['map', 'maps']);
  const UNDO_PHRASES = [['undo'], ['scratch', 'that'], ['take', 'that', 'back'], ['go', 'back']];
  const RESET_PHRASES = [['new', 'draft'], ['reset', 'draft'], ['reset', 'the', 'draft'], ['clear', 'draft'],
    ['clear', 'the', 'draft'], ['start', 'over']];
  const STOP = new Set(('a an and the is are am was were be being has have had got get gets with then also '
    + 'um uh uhm er ah oh hmm okay ok alright so on for to of in at it its that this those these there here '
    + 'pick picks picked picking took take takes taking chose choose chosen choosing going gonna go lock locked '
    + 'locking select selected selecting plus too as team side now next last second third player players brawler '
    + 'brawlers please yeah yes just like will would probably think put add added enter entered he she '
    + 'first one two three lets let').split(' '));

  // Spoken forms speech recognition commonly returns, keyed by normalised text → brawler label.
  const ALIASES = {
    'eightbit': '8-Bit', '8bit': '8-Bit', 'eight': '8-Bit', '8': '8-Bit', 'ape': '8-Bit', 'apes': '8-Bit',
    'apebit': '8-Bit', 'apeit': '8-Bit', 'abit': '8-Bit', 'abet': '8-Bit', 'eightbet': '8-Bit', 'eightbits': '8-Bit',
    '8bits': '8-Bit', 'atebit': '8-Bit', 'eightbid': '8-Bit', 'eightbitt': '8-Bit', 'apebet': '8-Bit', 'ally': 'Alli', 'allie': 'Alli', 'ali': 'Alli', 'barely': 'Barley',
    'bee': 'Bea', 'b': 'Bea', 'bell': 'Belle', 'bel': 'Belle', 'barry': 'Berry', 'beri': 'Berry',
    'bebe': 'Bibi', 'bb': 'Bibi', 'bibby': 'Bibi', 'bonny': 'Bonnie', 'bonney': 'Bonnie', 'bow': 'Bo', 'beau': 'Bo', 'broke': 'Brock', 'brok': 'Brock',
    'baron': 'Byron', 'karl': 'Carl', 'chuk': 'Chuck', 'cold': 'Colt', 'cosmos': 'Cosmo', 'crowe': 'Crow',
    'daryl': 'Darryl', 'darrel': 'Darryl', 'darrell': 'Darryl', 'dug': 'Doug', 'drako': 'Draco',
    'dynamite': 'Dynamike', 'dynamic': 'Dynamike', 'dinamike': 'Dynamike', 'primo': 'El Primo', 'lprimo': 'El Primo',
    'ems': 'Emz', 'emms': 'Emz', 'ms': 'Emz', 'finks': 'Finx', 'phinx': 'Finx', 'phinks': 'Finx',
    'gail': 'Gale', 'jean': 'Gene', 'gg': 'Gigi', 'glowey': 'Glowy', 'glowie': 'Glowy', 'grey': 'Gray',
    'grif': 'Griff', 'grahm': 'Grom', 'gromm': 'Grom', 'gas': 'Gus', 'guss': 'Gus', 'jackie': 'Jacky',
    'jayyong': 'Jae-Yong', 'jayyoung': 'Jae-Yong', 'jaeyoung': 'Jae-Yong', 'jesse': 'Jessie', 'jessy': 'Jessie',
    'jojo': 'Juju', 'causey': 'Kaze', 'kazay': 'Kaze', 'kaz': 'Kaze', 'kitt': 'Kit', 'larry': 'Larry & Lawrie',
    'lawrie': 'Larry & Lawrie', 'laurie': 'Larry & Lawrie', 'larryandlaurie': 'Larry & Lawrie',
    'larryandlawrie': 'Larry & Lawrie', 'lilly': 'Lily', 'lili': 'Lily', 'lu': 'Lou', 'loo': 'Lou', 'lew': 'Lou',
    'loomy': 'Lumi', 'lumie': 'Lumi', 'lumey': 'Lumi', 'maisy': 'Maisie', 'macy': 'Maisie', 'maisey': 'Maisie',
    'mazy': 'Maisie', 'mandie': 'Mandy', 'melody': 'Melodie', 'miko': 'Mico', 'meeko': 'Mico', 'mikko': 'Mico',
    'meena': 'Mina', 'mena': 'Mina', 'mo': 'Moe', 'mow': 'Moe', 'morethis': 'Mortis', 'mortise': 'Mortis',
    'mortice': 'Mortis', 'misterp': 'Mr. P', 'mrpee': 'Mr. P', 'misterpee': 'Mr. P', 'naja': 'Najia',
    'najiya': 'Najia', 'nanny': 'Nani', 'nonny': 'Nani', 'neeta': 'Nita', 'norry': 'Nori', 'olly': 'Ollie',
    'oli': 'Ollie', 'perl': 'Pearl', 'poko': 'Poco', 'art': 'R-T', 'aretea': 'R-T', 'ray': 'Rey', 'reco': 'Rico',
    'roughs': 'Ruffs', 'rufs': 'Ruffs', 'ruff': 'Ruffs', 'rough': 'Ruffs', 'shelley': 'Shelly', 'serious': 'Sirius',
    'cirrus': 'Sirius', 'squeek': 'Squeak', 'starnova': 'Starr Nova', 'stew': 'Stu', 'stoo': 'Stu',
    'serge': 'Surge', 'terra': 'Tara', 'thunderfrog': 'Thunder Frogs', 'tic': 'Tick', 'vins': 'Vince',
    'ziggie': 'Ziggy',
  };

  function lev(a, b) {
    if (a === b) return 0;
    let prev = Array.from({ length: b.length + 1 }, (_, j) => j);
    for (let i = 1; i <= a.length; i++) {
      const cur = [i];
      for (let j = 1; j <= b.length; j++) {
        cur[j] = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
      }
      prev = cur;
    }
    return prev[b.length];
  }

  // A rough sound-alike key ("Mortice" ≈ "Mortis") for longer names the recogniser misspells.
  function phon(s) {
    s = s.toLowerCase().replace(/[^a-z]/g, '')
      .replace(/ph/g, 'f').replace(/ck/g, 'k').replace(/c(?=[eiy])/g, 's').replace(/[cq]/g, 'k')
      .replace(/x/g, 'ks').replace(/z/g, 's').replace(/gh/g, '').replace(/^kn/, 'n').replace(/^wr/, 'r');
    if (!s) return '';
    const head = /[aeiouy]/.test(s[0]) ? 'a' : s[0];
    return (head + s.slice(1).replace(/[aeiouyhw]/g, '')).replace(/(.)\1+/g, '$1');
  }

  const fuzzLimit = len => len >= 8 ? 2 : len >= 5 ? 1 : 0;

  // Build lookup tables once per brawler/map list.
  function index(brawlers, maps) {
    const byLabel = new Map(brawlers.map(b => [b.label, b]));
    const bs = brawlers.map(b => ({ item: b, key: norm(b.label), sound: phon(b.label) }));
    const soundCount = {};
    for (const b of bs) soundCount[b.sound] = (soundCount[b.sound] || 0) + 1;
    const alias = {};
    for (const [spoken, label] of Object.entries(ALIASES)) if (byLabel.has(label)) alias[spoken] = byLabel.get(label);
    return { bs, soundCount, alias, ms: maps.map(m => ({ item: m, key: norm(m.name) })) };
  }

  const isKeyword = t => t in SIDE_OF || REMOVE_WORDS.has(t) || MAP_WORDS.has(t);

  // The best brawler or map starting at tokens[i], longest phrase first.
  function matchAt(tokens, i, idx, wantMap) {
    if (STOP.has(tokens[i]) && !(tokens[i] in idx.alias)) {
      // A filler word can still start a known mishearing ("a bit" → 8-Bit).
      for (let n = Math.min(3, tokens.length - i); n >= 2; n--) {
        const joined = tokens.slice(i, i + n).join('');
        if (joined in idx.alias) return { kind: 'brawler', item: idx.alias[joined], d: 0, n };
      }
      return null;
    }
    for (let n = Math.min(5, tokens.length - i); n >= 1; n--) {
      const slice = tokens.slice(i, i + n);
      const joined = slice.join('');
      // Map names may contain side words ("Hard Rock Mine"); brawler phrases can't span a command word.
      const spansKeyword = slice.some(isKeyword);
      if (isKeyword(slice[0]) || (n > 1 && STOP.has(slice[n - 1]) && !(joined in idx.alias))) continue;
      let best = null, tie = false;
      const consider = (kind, item, d) => {
        if (!best || d < best.d) { best = { kind, item, d, n }; tie = false; } else if (d === best.d && best.item !== item) tie = true;
      };
      for (const m of idx.ms) {
        // A one-word map only counts when it's said after "map" or matches exactly.
        const limit = n === 1 && !wantMap ? 0 : fuzzLimit(m.key.length);
        if (Math.abs(m.key.length - joined.length) <= limit) {
          const d = lev(joined, m.key);
          if (d <= limit) consider('map', m.item, d);
        }
      }
      if (!wantMap && !spansKeyword) {
        if (joined in idx.alias) consider('brawler', idx.alias[joined], 0);
        for (const b of idx.bs) {
          const limit = fuzzLimit(b.key.length);
          if (Math.abs(b.key.length - joined.length) > limit) continue;
          const d = lev(joined, b.key);
          if (d <= limit) consider('brawler', b.item, d);
        }
        if (!best && n <= 2 && joined.length >= 4) {
          const sound = phon(joined);
          const hit = sound.length >= 3 && idx.soundCount[sound] === 1 && idx.bs.find(b => b.sound === sound);
          if (hit) consider('brawler', hit.item, 1.5);
        }
      }
      if (best && !tie) return best;
    }
    return null;
  }

  function tokenize(text) {
    return text.toLowerCase().replace(/&/g, ' and ').replace(/[’‘]/g, "'")
      .replace(/'re\b/g, ' are').replace(/'ve\b/g, ' have').replace(/'m\b/g, ' am').replace(/'ll\b/g, ' will')
      .replace(/'/g, '').replace(/[^a-z0-9]+/g, ' ').trim().split(' ').filter(Boolean);
  }

  const startsWith = (tokens, i, phrase) => phrase.every((w, k) => tokens[i + k] === w);

  /**
   * Parse one utterance into commands:
   *   {type:'map', map} · {type:'add', side:'bans'|'ours'|'enemies'|null, brawler} · {type:'remove', brawler}
   *   {type:'first', side} · {type:'undo'} · {type:'reset'}
   * side null means "whoever is next" (decided by the page). Unknown words are returned for feedback.
   */
  function parse(text, brawlers, maps, idx) {
    idx = idx || index(brawlers, maps);
    const tokens = tokenize(text);
    const commands = [], unknown = [];
    let side = null, mode = null, sideAt = -1;
    for (let i = 0; i < tokens.length;) {
      const t = tokens[i];
      const undo = UNDO_PHRASES.find(p => startsWith(tokens, i, p));
      if (undo) { commands.push({ type: 'undo' }); i += undo.length; continue; }
      const reset = RESET_PHRASES.find(p => startsWith(tokens, i, p));
      if (reset) { commands.push({ type: 'reset' }); i += reset.length; continue; }
      // "banned" is often heard as "been"; "have been" is just grammar.
      if (t === 'been' && ['have', 'has', 'had'].includes(tokens[i - 1])) { i++; continue; }
      if (t in SIDE_OF) { side = SIDE_OF[t]; mode = null; sideAt = commands.length; i++; continue; }
      if (REMOVE_WORDS.has(t)) { mode = 'remove'; i++; continue; }
      if (MAP_WORDS.has(t)) { mode = 'map'; i++; continue; }
      if (t === 'first' && side && side !== 'bans' && sideAt === commands.length) {
        commands.push({ type: 'first', side }); i++; continue;
      }
      const hit = matchAt(tokens, i, idx, mode === 'map');
      if (hit) {
        if (hit.kind === 'map') { commands.push({ type: 'map', map: hit.item }); mode = null; }
        else if (mode === 'remove') commands.push({ type: 'remove', brawler: hit.item });
        else commands.push({ type: 'add', side, brawler: hit.item });
        i += hit.n;
        continue;
      }
      if (!STOP.has(t)) unknown.push(t);
      i++;
    }
    // "Gus for us", "Mortis and Edgar are banned": a trailing side word applies to the names before it.
    if (side && sideAt === commands.length) {
      for (let k = commands.length - 1; k >= 0 && commands[k].type === 'add' && commands[k].side === null; k--) {
        commands[k].side = side;
      }
    }
    const score = commands.length * 10 - unknown.length;
    return { text, commands, unknown, score };
  }

  // Recognisers return several guesses; keep the one that reads most like a draft command.
  function best(alternatives, brawlers, maps) {
    const idx = index(brawlers, maps);
    let top = null;
    for (const text of alternatives) {
      if (!text || !text.trim()) continue;
      const p = parse(text, brawlers, maps, idx);
      if (!top || p.score > top.score) top = p;
    }
    return top;
  }

  // ---- Engines -------------------------------------------------------------------------------------------
  // Both expose start()/stop() and call handlers.onInterim(text), onResult([alternatives]), onState(bool),
  // onError(message). Listening is continuous until stop().

  // Chrome can recognise on the device with a boosted phrase list (brawler and map names), which fixes most
  // misheard names without an account. Chrome's English speech pack is a one-time download per browser; the
  // page starts it on the first click or key press (Chrome requires one), and the mic waits for it if needed.
  const LOCAL_ERRORS = new Set(['phrases-not-supported', 'language-not-supported', 'service-not-allowed']);
  const LOCAL_OPTS = { langs: ['en-US'], processLocally: true };
  const LOCAL_WAIT_MS = 10000;
  const speechClass = () => root.SpeechRecognition || root.webkitSpeechRecognition;
  let installing = null;
  function installLocal(SR) {
    installing = installing || SR.install(LOCAL_OPTS).catch(() => false).finally(() => { installing = null; });
    return installing;
  }
  // Resolves true when on-device recognition can be used now; with wait, waits for a pending download first.
  async function localSpeechReady(SR, wait, onWait) {
    if (!SR || !SR.available || !SR.install || !root.SpeechRecognitionPhrase) return false;
    try {
      const status = await SR.available(LOCAL_OPTS);
      if (status === 'available') return true;
      if (status !== 'downloadable' && status !== 'downloading') return false;
      const done = installLocal(SR);
      if (!wait) return false;
      if (onWait) onWait();
      return await done;
    } catch { return false; }
  }
  const prepareLocal = () => localSpeechReady(speechClass(), false);

  function browserEngine(handlers, phrases, waitMs = LOCAL_WAIT_MS) {
    const SR = root.SpeechRecognition || root.webkitSpeechRecognition;
    if (!SR) return null;
    let rec = null, wanted = false, local = false, localRefused = false, pending = false;
    const make = () => {
      const r = new SR();
      r.lang = 'en-US'; r.continuous = true; r.interimResults = true; r.maxAlternatives = 5;
      if (local) {
        try {
          r.processLocally = true;
          r.phrases = phrases.map(p => new root.SpeechRecognitionPhrase(p, 5.0));
        } catch { local = false; localRefused = true; return make(); }
      }
      r.onresult = e => {
        for (let k = e.resultIndex; k < e.results.length; k++) {
          const res = e.results[k];
          if (res.isFinal) handlers.onResult(Array.from(res, a => a.transcript));
          else handlers.onInterim(res[0].transcript);
        }
      };
      r.onerror = e => {
        if (e.error === 'no-speech' || e.error === 'aborted') return;
        // On-device recognition refused: drop back to the cloud recogniser (onend restarts it).
        if (local && LOCAL_ERRORS.has(e.error)) { local = false; localRefused = true; rec = null; return; }
        wanted = false;
        handlers.onError(e.error === 'not-allowed' ? 'Microphone access was blocked.' : `Speech error: ${e.error}`);
      };
      // Chrome ends a session after a pause; keep listening until the user turns the mic off.
      r.onend = () => {
        if (!wanted) return handlers.onState(false);
        try { rec = rec || make(); rec.start(); } catch { wanted = false; handlers.onState(false); }
      };
      return r;
    };
    return {
      name: 'browser',
      get local() { return local; },
      get pending() { return pending; },
      async start() {
        if (!local && !localRefused && phrases && phrases.length) {
          const ready = localSpeechReady(SR, true, () => handlers.onNotice && handlers.onNotice('Getting voice ready (one-time download)…'));
          const ok = await Promise.race([ready, new Promise(r => setTimeout(() => r(null), waitMs))]);
          if (ok) { local = true; rec = null; }
          // Download still running: listen now and switch to on-device as soon as it's done.
          else if (ok === null) { pending = true; ready.then(done => {
            pending = false;
            if (!done || !wanted || local || localRefused) return;
            local = true;
            const old = rec; rec = null;
            if (old) old.stop(); // its onend starts the on-device recogniser
            handlers.onState(true);
          }); }
        }
        wanted = true; rec = rec || make(); rec.start(); handlers.onState(true);
      },
      stop() { wanted = false; if (rec) rec.stop(); },
    };
  }

  const SDK_URL = 'https://cdn.jsdelivr.net/npm/microsoft-cognitiveservices-speech-sdk@1.53.0/distrib/browser/microsoft.cognitiveservices.speech.sdk.bundle-min.js';
  let sdkLoading = null;
  function loadSdk() {
    if (root.SpeechSDK) return Promise.resolve(root.SpeechSDK);
    sdkLoading = sdkLoading || new Promise((ok, fail) => {
      const s = document.createElement('script');
      s.src = SDK_URL; s.async = true;
      s.onload = () => root.SpeechSDK ? ok(root.SpeechSDK) : fail(new Error('Speech SDK missing'));
      s.onerror = () => { sdkLoading = null; fail(new Error('Couldn\'t load the Azure Speech SDK')); };
      document.head.append(s);
    });
    return sdkLoading;
  }

  async function speechToken() {
    const r = await fetch('/api/speech');
    const body = await r.json();
    return body.enabled ? body : null;
  }

  // Azure Speech with a phrase list of every brawler and map name, which is what fixes most misheard names.
  function azureEngine(handlers, phrases) {
    let rec = null, refresh = null;
    const close = () => { clearInterval(refresh); refresh = null; if (rec) { rec.close(); rec = null; } };
    return {
      name: 'azure',
      async start() {
        const [sdk, auth] = await Promise.all([loadSdk(), speechToken()]);
        if (!auth) throw new Error('Azure Speech is not configured');
        const config = sdk.SpeechConfig.fromAuthorizationToken(auth.token, auth.region);
        config.speechRecognitionLanguage = 'en-US';
        config.outputFormat = sdk.OutputFormat.Detailed;
        rec = new sdk.SpeechRecognizer(config, sdk.AudioConfig.fromDefaultMicrophoneInput());
        sdk.PhraseListGrammar.fromRecognizer(rec).addPhrases(phrases);
        rec.recognizing = (_, e) => handlers.onInterim(e.result.text);
        rec.recognized = (_, e) => {
          if (e.result.reason !== sdk.ResultReason.RecognizedSpeech) return;
          let alts = [e.result.text];
          try {
            const json = JSON.parse(e.result.properties.getProperty(sdk.PropertyId.SpeechServiceResponse_JsonResult));
            alts = [...new Set((json.NBest || []).flatMap(n => [n.Display, n.Lexical]).filter(Boolean))];
          } catch {}
          handlers.onResult(alts.length ? alts : [e.result.text]);
        };
        rec.canceled = (_, e) => {
          if (e.reason === sdk.CancellationReason.Error) handlers.onError(`Azure Speech: ${e.errorDetails}`);
          close(); handlers.onState(false);
        };
        // Tokens last 10 minutes.
        refresh = setInterval(async () => { const a = await speechToken().catch(() => null); if (a && rec) rec.authorizationToken = a.token; }, 8 * 60 * 1000);
        try { await new Promise((ok, fail) => rec.startContinuousRecognitionAsync(ok, fail)); }
        catch (e) { close(); throw e instanceof Error ? e : new Error(String(e)); }
        handlers.onState(true);
      },
      stop() {
        if (!rec) return handlers.onState(false);
        const r = rec;
        r.stopContinuousRecognitionAsync(() => { close(); handlers.onState(false); }, () => { close(); handlers.onState(false); });
      },
    };
  }

  // Azure when the server has a key (better with game names), otherwise the browser's recogniser.
  async function createEngine(handlers, phrases) {
    try {
      if (await speechToken()) return azureEngine(handlers, phrases);
    } catch {}
    return browserEngine(handlers, phrases);
  }

  const api = { parse, best, tokenize, index, phon, lev, createEngine, browserEngine, prepareLocal, browserSupported: () => !!(root.SpeechRecognition || root.webkitSpeechRecognition) };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.TrueVoice = api;
})(typeof window !== 'undefined' ? window : globalThis);
