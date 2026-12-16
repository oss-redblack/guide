#!/usr/bin/env python3
"""Build epg.channels.xml: all EN/FR channels (FR, CA, UK, IE, BE, CH, LU, US cable) + EN/FR sports
worldwide + TUDN + Eleven Sports. One source per channel; channels that return 0 programmes
are re-sourced from the next-best site, up to PASSES times.
Each site is grabbed in its own process, so one crashing site config only loses its own channels.
Usage: python3 build_channels.py build <path-to-iptv-org-epg> <channels.xml>
       python3 build_channels.py grab  <path-to-iptv-org-epg> <channels.xml> <guide.xml> [days]"""
import re, glob, sys, subprocess, collections, os, gzip
from concurrent.futures import ThreadPoolExecutor

MODE, EPG, OUT = sys.argv[1], os.path.abspath(sys.argv[2]), sys.argv[3]
PASSES = int(os.environ.get("PASSES", 3))
LIMIT = int(os.environ.get("LIMIT", 0))  # testing: cap channel count
RANK = ['canalplus.com', 'programme-tv.net', 'tv.sfr.fr', 'tvhebdo.com', 'tvpassport.com', 'tvtv.us', 'sky.com',
        'mytelly.co.uk', 'player.ee.co.uk', 'virgintvgo.virginmedia.com', 'entertainment.ie', 'tvireland.ie',
        'pickx.be', 'mon-programme-tv.be', 'tv.blue.ch', 'tv.post.lu', 'beinsports.com', 'dstv.com', 'gatotv.com']
COUNTRIES = {'fr', 'ca', 'uk', 'ie', 'be', 'ch', 'lu', 'us'}
SPORT = re.compile(r'sport|bein|espn|tsn|rds|dazn|eurosport|golazo|soccer|fubo|goltv|tudn|premier|eleven|equipe|yesnetwork|nba|nfl|nhl|mlb', re.I)
LOCAL_US = re.compile(r'^[KW][A-Z]{2,3}[A-Z0-9]*$')  # OTA call signs, thousands of them
FAST = {'plex.tv', 'i.mjh.nz', 'pluto.tv', 'xumo.tv', 'watchyour.tv', 'samsungtvplus.com', 'tubitv.com'}  # free streaming; sports only
BROKEN = {'foxtel.com.au'}  # site configs that crash the grabber
FEED = ['HD', 'SD', 'East', '', 'France']
EXTRA = [('tv-programme.telecablesat.fr', '2024', 'fr', 'ElevenSports1.be@SD', 'Eleven Sports 1'),
         ('tv-programme.telecablesat.fr', '2025', 'fr', 'ElevenSports2.be@SD', 'Eleven Sports 2'),
         ('tv-programme.telecablesat.fr', '2381', 'fr', 'ElevenSports3.be@SD', 'Eleven Sports 3')]
CH = re.compile(r'<channel ([^>]*)>([^<]*)</channel>'); AT = re.compile(r'(\w+)="([^"]*)"')
LOG = re.compile(r'\] (\S+) \(\w+\) - (\S+) - .*?\((\d+) programs\)')

def prio(site): return RANK.index(site) if site in RANK else len(RANK)

# every candidate (site, line) per base id
cands = collections.defaultdict(dict)
for f in glob.glob(f'{EPG}/sites/*/*.channels.xml'):
    for m in CH.finditer(open(f, encoding='utf8', errors='ignore').read()):
        a = dict(AT.findall(m.group(1))); x = a.get('xmltv_id', ''); s = a.get('site')
        if not x or s in BROKEN: continue
        base = x.split('@')[0]; name, _, cc = base.rpartition('.')
        if not x.startswith('TUDN.'):
            if a.get('lang') not in ('en', 'fr'): continue
            if cc not in COUNTRIES and not SPORT.search(base): continue
            if s in FAST and not SPORT.search(base): continue
        if cc == 'us' and LOCAL_US.match(name): continue
        cands[x].setdefault(s, m.group(0))

best = {}  # one feed per base id
for x in cands:
    b, _, feed = x.partition('@'); r = FEED.index(feed) if feed in FEED else 9
    if b not in best or r < best[b][0]: best[b] = (r, x)
current = {x: min(cands[x], key=prio) for _, x in best.values()}
for s, i, l, x, n in EXTRA:
    cands[x] = {s: f'<channel site="{s}" site_id="{i}" lang="{l}" xmltv_id="{x}">{n}</channel>'}; current[x] = s
if LIMIT: current = dict(sorted(current.items())[:LIMIT])

def write(path, chans):
    with open(path, 'w') as fh:
        fh.write('<?xml version="1.0" encoding="UTF-8"?>\n<channels>\n')
        fh.writelines(f'  {cands[x][s]}\n' for x, s in sorted(chans.items()))
        fh.write('</channels>\n')

SITE = re.compile(r'site="([^"]+)"')
def grab(lines, days, out_xml):
    """Grab per site in parallel; merge into one XMLTV file. Returns combined log."""
    by = collections.defaultdict(list)
    for l in lines: by[SITE.search(l).group(1)].append(l)
    os.makedirs('/tmp/sites', exist_ok=True)
    def one(site):
        cf, of = f'/tmp/sites/{site}.channels.xml', f'/tmp/sites/{site}.guide.xml'
        with open(cf, 'w') as fh:
            fh.write('<?xml version="1.0" encoding="UTF-8"?>\n<channels>\n' + ''.join(f'  {l}\n' for l in by[site]) + '</channels>\n')
        if os.path.exists(of): os.remove(of)
        try:
            r = subprocess.run(['npm', 'run', 'grab', '--', f'--channels={cf}', f'--output={of}', f'--days={days}',
                                '--maxConnections=10', '--timeout=15000'], cwd=EPG, capture_output=True, text=True, timeout=3600)
            log = r.stdout
        except subprocess.TimeoutExpired as e:
            log = (e.stdout or b'').decode(errors='ignore') if isinstance(e.stdout, bytes) else (e.stdout or '')
        print(f'  {site}: {sum(1 for *_, n in LOG.findall(log) if int(n))}/{len(by[site])}', flush=True)
        return log, (open(of, encoding='utf8').read() if os.path.exists(of) else '')
    with ThreadPoolExecutor(4) as ex: results = list(ex.map(one, sorted(by)))
    chans, progs = [], []
    for _, xml in results:
        chans += re.findall(r'<channel .*?</channel>', xml, re.S); progs += re.findall(r'<programme .*?</programme>', xml, re.S)
    with open(out_xml, 'w', encoding='utf8') as fh:
        fh.write('<?xml version="1.0" encoding="UTF-8"?>\n<tv>\n' + '\n'.join(chans + progs) + '\n</tv>\n')
    return ''.join(l for l, _ in results)

if MODE == 'grab':
    lines = [l.strip() for l in open(OUT, encoding='utf8') if l.strip().startswith('<channel ')]
    dest, days = sys.argv[4], sys.argv[5] if len(sys.argv) > 5 else '3'
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    grab(lines, days, dest)
    with open(dest, 'rb') as src, gzip.open(dest + '.gz', 'wb') as gz: gz.write(src.read())
    print(f'guide -> {dest}(.gz)'); sys.exit(0)

good, tried, todo = {}, collections.defaultdict(set), dict(current)
for p in range(PASSES):
    if not todo: break
    log = grab([cands[x][s] for x, s in todo.items()], 1, '/tmp/probe.guide.xml')
    res = LOG.findall(log)
    tot = collections.Counter(s for s, _, _ in res); ok = collections.Counter(s for s, _, n in res if int(n))
    nxt = {}
    for s, x, n in res:
        tried[x].add(s)
        if int(n): good[x] = s
    for x in todo:
        if x in good: continue
        alts = [s for s in cands[x] if s not in tried[x] and not (tot[s] and not ok[s])]  # skip sites dead this pass
        if alts: nxt[x] = max(alts, key=lambda s: (ok[s] / tot[s] if tot[s] else .5, -prio(s)))
    print(f'pass {p+1}: {sum(1 for _,x,n in res if int(n))}/{len(res)} ok, {len(nxt)} to retry', flush=True)
    todo = nxt

write(OUT, good)
print(f'{len(good)} working channels -> {OUT}')
#!/usr/bin/env python3
"""Build epg.channels.xml: all EN/FR channels (FR, CA, UK, IE, BE, CH, LU, US cable) + EN/FR sports
worldwide + TUDN + Eleven Sports. One source per channel; channels that return 0 programmes
are re-sourced from the next-best site, up to PASSES times.
Usage: python3 build_channels.py <path-to-iptv-org-epg> <out.xml>"""
import re, glob, sys, subprocess, collections, os

EPG, OUT = sys.argv[1], sys.argv[2]
PASSES = int(os.environ.get("PASSES", 3))
LIMIT = int(os.environ.get("LIMIT", 0))  # testing: cap channel count
RANK = ['canalplus.com', 'programme-tv.net', 'tv.sfr.fr', 'tvhebdo.com', 'tvpassport.com', 'tvtv.us', 'sky.com',
        'mytelly.co.uk', 'player.ee.co.uk', 'virgintvgo.virginmedia.com', 'entertainment.ie', 'tvireland.ie',
        'pickx.be', 'mon-programme-tv.be', 'tv.blue.ch', 'tv.post.lu', 'beinsports.com', 'dstv.com', 'gatotv.com']
COUNTRIES = {'fr', 'ca', 'uk', 'ie', 'be', 'ch', 'lu', 'us'}
SPORT = re.compile(r'sport|bein|espn|tsn|rds|dazn|eurosport|golazo|soccer|fubo|goltv|tudn|premier|eleven|equipe|yesnetwork|nba|nfl|nhl|mlb', re.I)
LOCAL_US = re.compile(r'^[KW][A-Z]{2,3}[A-Z0-9]*$')  # OTA call signs, thousands of them
FAST = {'plex.tv', 'i.mjh.nz'}  # free streaming channels; keep only sports ones
FEED = ['HD', 'SD', 'East', '', 'France']
EXTRA = [('tv-programme.telecablesat.fr', '2024', 'fr', 'ElevenSports1.be@SD', 'Eleven Sports 1'),
         ('tv-programme.telecablesat.fr', '2025', 'fr', 'ElevenSports2.be@SD', 'Eleven Sports 2'),
         ('tv-programme.telecablesat.fr', '2381', 'fr', 'ElevenSports3.be@SD', 'Eleven Sports 3')]
CH = re.compile(r'<channel ([^>]*)>([^<]*)</channel>'); AT = re.compile(r'(\w+)="([^"]*)"')
LOG = re.compile(r'\] (\S+) \(\w+\) - (\S+) - .*?\((\d+) programs\)')

def prio(site): return RANK.index(site) if site in RANK else len(RANK)

# every candidate (site, line) per base id
cands = collections.defaultdict(dict)
for f in glob.glob(f'{EPG}/sites/*/*.channels.xml'):
    for m in CH.finditer(open(f, encoding='utf8', errors='ignore').read()):
        a = dict(AT.findall(m.group(1))); x = a.get('xmltv_id', ''); s = a.get('site')
        if not x: continue
        base = x.split('@')[0]; name, _, cc = base.rpartition('.')
        if not x.startswith('TUDN.'):
            if a.get('lang') not in ('en', 'fr'): continue
            if cc not in COUNTRIES and not SPORT.search(base): continue
            if s in FAST and not SPORT.search(base): continue
        if cc == 'us' and LOCAL_US.match(name): continue
        cands[x].setdefault(s, m.group(0))

best = {}  # one feed per base id
for x in cands:
    b, _, feed = x.partition('@'); r = FEED.index(feed) if feed in FEED else 9
    if b not in best or r < best[b][0]: best[b] = (r, x)
current = {x: min(cands[x], key=prio) for _, x in best.values()}
for s, i, l, x, n in EXTRA:
    cands[x] = {s: f'<channel site="{s}" site_id="{i}" lang="{l}" xmltv_id="{x}">{n}</channel>'}; current[x] = s
if LIMIT: current = dict(sorted(current.items())[:LIMIT])

def write(path, chans):
    with open(path, 'w') as fh:
        fh.write('<?xml version="1.0" encoding="UTF-8"?>\n<channels>\n')
        fh.writelines(f'  {cands[x][s]}\n' for x, s in sorted(chans.items()))
        fh.write('</channels>\n')

good, tried, todo = {}, collections.defaultdict(set), dict(current)
for p in range(PASSES):
    if not todo: break
    write('/tmp/probe.xml', todo)
    log = subprocess.run(['npm', 'run', 'grab', '--', '--channels=/tmp/probe.xml', '--output=/tmp/probe.guide.xml',
                          '--days=1', '--maxConnections=15', '--timeout=15000'],
                         cwd=EPG, capture_output=True, text=True).stdout
    res = LOG.findall(log)
    tot = collections.Counter(s for s, _, _ in res); ok = collections.Counter(s for s, _, n in res if int(n))
    nxt = {}
    for s, x, n in res:
        tried[x].add(s)
        if int(n): good[x] = s
    for x in todo:
        if x in good: continue
        alts = [s for s in cands[x] if s not in tried[x] and not (tot[s] and not ok[s])]  # skip sites dead this pass
        if alts: nxt[x] = max(alts, key=lambda s: (ok[s] / tot[s] if tot[s] else .5, -prio(s)))
    print(f'pass {p+1}: {sum(1 for _,x,n in res if int(n))}/{len(res)} ok, {len(nxt)} to retry', flush=True)
    todo = nxt

write(OUT, good)
print(f'{len(good)} working channels -> {OUT}')
