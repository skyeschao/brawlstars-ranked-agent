"""Voice eval: neural TTS in several accents → Google speech recognition (Chrome's backend) → transcripts.

    pip install edge-tts SpeechRecognition miniaudio
    python tools/voice_eval/gen.py [train|holdout|fresh]   # fetch transcripts (cached; only new utterances are fetched)
    node tools/voice_eval/check.js [train|holdout|fresh]   # score web/assets/voice.js against them (no network)

Each set is a JSON list of {id, text, voice, expect, alts}; `alts` are the recogniser's alternatives, which check.js
passes to TrueVoice.best() just as the page does. `train` was used to find fixes, `holdout` to check them, and
`fresh` was only scored. check.js also runs chatter.txt, which should produce no commands.
"""
import asyncio, io, json, os, random, sys, wave
import edge_tts, miniaudio
import speech_recognition as sr

HERE = os.path.dirname(os.path.abspath(__file__))
NAMES = json.load(open(os.path.join(HERE, 'names.json'), encoding='utf-8'))


def train():
    voices = ['en-US-GuyNeural', 'en-US-JennyNeural', 'en-GB-RyanNeural', 'en-AU-NatashaNeural', 'en-IN-PrabhatNeural',
              'en-US-AriaNeural', 'en-CA-LiamNeural']
    out = []
    for i, lab in enumerate(NAMES['brawlers']):
        for j, (tpl, side) in enumerate([('ban {}', 'bans'), ('we pick {}', 'ours'), ('they pick {}', 'enemies')]):
            out.append({'id': f'b{i}-{j}', 'text': tpl.format(lab), 'voice': voices[(i + j * 3) % len(voices)],
                        'expect': [f'add {side} {lab}']})
    for i, m in enumerate(NAMES['maps']):
        for j in range(2):
            out.append({'id': f'm{i}-{j}', 'text': f'map {m}', 'voice': voices[(i * 2 + j) % len(voices)], 'expect': [f'map {m}']})
    extra = [('ban Mortis and Edgar', ['add bans Mortis', 'add bans Edgar']),
             ('we pick Gus, they pick Piper and Byron', ['add ours Gus', 'add enemies Piper', 'add enemies Byron']),
             ('they pick first', ['first enemies']), ('we pick first', ['first ours']), ('undo', ['undo']),
             ('remove Piper', ['remove Piper']), ('new draft', ['reset']), ('ban Lou and Colette', ['add bans Lou', 'add bans Colette'])]
    for i, (t, e) in enumerate(extra):
        for j, v in enumerate(voices[:3]):
            out.append({'id': f'x{i}-{j}', 'text': t, 'voice': v, 'expect': e})
    return out


def holdout():
    voices = ['en-US-ChristopherNeural', 'en-US-MichelleNeural', 'en-GB-SoniaNeural', 'en-IE-ConnorNeural',
              'en-US-EricNeural', 'en-NZ-MitchellNeural', 'en-ZA-LukeNeural', 'en-US-AndrewNeural', 'en-US-EmmaNeural']
    tpls = [('ban {}', 'bans'), ('{} for us', 'ours'), ('they took {}', 'enemies'), ('enemy has {}', 'enemies'),
            ('we have {}', 'ours'), ('{} is banned', 'bans')]
    out = []
    for i, lab in enumerate(NAMES['brawlers']):
        tpl, side = tpls[i % len(tpls)]
        for j in range(2):
            out.append({'id': f'h{i}-{j}', 'text': tpl.format(lab), 'voice': voices[(i * 2 + j) % len(voices)],
                        'expect': [f'add {side} {lab}']})
    for i, m in enumerate(NAMES['maps']):
        out.append({'id': f'hm{i}', 'text': f'the map is {m}', 'voice': voices[i % len(voices)], 'expect': [f'map {m}']})
    chatter = ['okay what should I pick', 'hold on', 'let me think', 'that was close', 'nice', 'they are really good',
               'I am not sure about this one', 'give me a second', 'what do you think', 'this map is hard',
               'can you hear me', 'one more game', 'I like this team', 'good luck everyone', 'wait a minute']
    for i, t in enumerate(chatter):
        out.append({'id': f'hc{i}', 'text': t, 'voice': voices[i % len(voices)], 'expect': []})
    return out


def fresh():
    rnd = random.Random(7)
    voices = ['en-US-BrianNeural', 'en-US-AvaNeural', 'en-GB-ThomasNeural', 'en-AU-WilliamNeural', 'en-IN-NeerjaNeural',
              'en-PH-JamesNeural', 'en-SG-WayneNeural', 'en-US-SteffanNeural', 'en-GB-LibbyNeural']
    labels = NAMES['brawlers']
    tpls = [('ban {}', 'bans'), ('they picked {}', 'enemies'), ('we pick {}', 'ours'), ('{} for them', 'enemies'), ('ban {}', 'bans')]
    out = []
    for i, lab in enumerate(labels):
        tpl, side = tpls[i % len(tpls)]
        out.append({'id': f'f{i}', 'text': tpl.format(lab), 'voice': voices[i % len(voices)], 'expect': [f'add {side} {lab}']})
    for i in range(40):
        a, b = rnd.sample(labels, 2)
        out.append({'id': f'fp{i}', 'text': f'ban {a} and {b}', 'voice': voices[(i + 3) % len(voices)],
                    'expect': [f'add bans {a}', f'add bans {b}']})
    for i, m in enumerate(NAMES['maps']):
        out.append({'id': f'fm{i}', 'text': f'map {m}', 'voice': voices[(i + 5) % len(voices)], 'expect': [f'map {m}']})
    return out


SETS = {'train': (train, 'transcripts.json'), 'holdout': (holdout, 'holdout.json'), 'fresh': (fresh, 'fresh.json')}


async def synth(text, voice):
    buf = b''
    async for chunk in edge_tts.Communicate(text, voice).stream():
        if chunk['type'] == 'audio':
            buf += chunk['data']
    pcm = miniaudio.decode(buf, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1, sample_rate=16000)
    w = io.BytesIO()
    with wave.open(w, 'wb') as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(16000)
        f.writeframes(b'\0\0' * 4000 + pcm.samples.tobytes() + b'\0\0' * 4000)
    return w.getvalue()


def recognise(wav):
    r = sr.Recognizer()
    with sr.AudioFile(io.BytesIO(wav)) as src:
        audio = r.record(src)
    try:
        res = r.recognize_google(audio, language='en-US', show_all=True)
    except sr.UnknownValueError:
        return []
    return [a['transcript'] for a in (res.get('alternative', []) if isinstance(res, dict) else [])][:5]


async def main(name):
    make, file = SETS[name]
    out = os.path.join(HERE, file)
    done = {r['id']: r for r in json.load(open(out, encoding='utf-8'))} if os.path.exists(out) else {}
    todo = [c for c in make() if c['id'] not in done or done[c['id']]['text'] != c['text']]
    sem = asyncio.Semaphore(6)

    async def one(c):
        async with sem:
            for _ in range(3):
                try:
                    c['alts'] = await asyncio.to_thread(recognise, await synth(c['text'], c['voice']))
                    done[c['id']] = c
                    return
                except Exception as e:  # network hiccups and TTS rate limits
                    err = e
                    await asyncio.sleep(2)
            print('failed', c['id'], err, file=sys.stderr)

    await asyncio.gather(*map(one, todo))
    json.dump(sorted(done.values(), key=lambda r: r['id']), open(out, 'w', encoding='utf-8'), indent=0)
    print(f'{name}: {len(todo)} fetched, {len(done)} total')


if __name__ == '__main__':
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else 'train'))
