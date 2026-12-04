#!/usr/bin/env python3
# build_app_guide.py  v1.0.0
#
# Builds app-guide.json: a small guide for TV apps that cannot download and unpack the big
# public XMLTV files themselves (Samsung TVs). It keeps only the guide channels listed in
# app_channels.json and only the programmes from 3 hours ago to 48 hours ahead.
#
#   python3 build/build_app_guide.py [--gh guide.xml.gz] [--out app-guide.json]
#
# app_channels.json:  {"sources": {"KEY": "url", ...}, "channels": [["KEY", "guide channel id"], ...]}
# The source key "GH" is this repository's own guide (guide.xml.gz from the "guide" release).
#
# Output: {"generated": <unix s>, "from": <unix s>, "to": <unix s>,
#          "guide": {"KEY|guide channel id": [[start, stop, "title"], ...], ...}}  (unix seconds)
import gzip, io, json, os, sys, time, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
UA = 'tv-epg-logos app-guide builder'


def xmltv_time(s):
    try:
        return int(datetime.strptime(s.strip(), '%Y%m%d%H%M%S %z').timestamp())
    except (ValueError, AttributeError):
        return None


def open_source(url_or_path):
    if os.path.exists(url_or_path):
        raw = open(url_or_path, 'rb').read()
    else:
        req = urllib.request.Request(url_or_path, headers={'User-Agent': UA})
        raw = urllib.request.urlopen(req, timeout=180).read()
    if raw[:2] == b'\x1f\x8b':
        raw = gzip.decompress(raw)
    return io.BytesIO(raw)


def read(stream, wanted, lo, hi, out, key):
    n = 0
    for _, el in ET.iterparse(stream, events=('end',)):
        if el.tag != 'programme':
            if el.tag in ('channel',):
                el.clear()
            continue
        ch = el.get('channel')
        if ch in wanted:
            s, e = xmltv_time(el.get('start')), xmltv_time(el.get('stop'))
            t = el.findtext('title')
            if s and e and t and e >= lo and s <= hi:
                out.setdefault(key + '|' + ch, []).append([s, e, t.strip()])
                n += 1
        el.clear()
    return n


def main():
    args = sys.argv[1:]
    gh = args[args.index('--gh') + 1] if '--gh' in args else os.path.join(ROOT, 'guide.xml.gz')
    out_path = args[args.index('--out') + 1] if '--out' in args else 'app-guide.json'
    cfg = json.load(open(os.path.join(ROOT, 'app_channels.json')))
    sources = dict(cfg['sources'], GH=gh)
    wanted = {}
    for key, cid in cfg['channels']:
        wanted.setdefault(key, set()).add(cid)

    now = int(time.time())
    lo, hi = now - 3 * 3600, now + 48 * 3600
    guide, report = {}, []
    for key, ids in sorted(wanted.items()):
        url = sources.get(key)
        if not url:
            report.append('%s: no source url' % key); continue
        t0 = time.time()
        try:
            n = read(open_source(url), ids, lo, hi, guide, key)
            got = sum(1 for c in ids if key + '|' + c in guide)
            report.append('%s: %d/%d channels, %d programmes (%.0fs)' % (key, got, len(ids), n, time.time() - t0))
        except Exception as ex:   # one broken source must not stop the others
            report.append('%s: FAILED %s' % (key, ex))

    for k, v in guide.items():
        v.sort()
        dedup, last = [], None
        for p in v:
            if p[0] != last:
                dedup.append(p); last = p[0]
        guide[k] = dedup

    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump({'generated': now, 'from': lo, 'to': hi, 'guide': guide}, f,
                  ensure_ascii=False, separators=(',', ':'))
    print('\n'.join(report))
    print('%d of %d guide channels have programmes; %s = %.0f KB' % (
        len(guide), sum(len(v) for v in wanted.values()), out_path, os.path.getsize(out_path) / 1024))
    if not guide:
        sys.exit('empty guide, not publishing')


if __name__ == '__main__':
    main()
