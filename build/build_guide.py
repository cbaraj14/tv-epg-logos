#!/usr/bin/env python3
# build_guide.py  v1.1.0
#
# Builds guide.xml.gz for the channels in channels.json.
#   python3 build/build_guide.py grab-list  > grab.channels.xml   # channel list for the iptv-org grabber
#   python3 build/build_guide.py build [--grabbed grabbed.xml] [--days 5] [--logo-base URL]
#
# For every channel it looks at the grabbed listings and the public XMLTV files in
# sources.json, and keeps the one that reaches furthest ahead.
# Output: guide.xml.gz (channel ids = the ids in channels.json) and status.json.
import datetime as dt, gzip, io, json, os, re, sys, time, urllib.request
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape, quoteattr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UTC = dt.timezone.utc


def when(s):
    m = re.match(r'(\d{14})\s*([+-]\d{4})?', s or '')
    if not m:
        return None
    t = dt.datetime.strptime(m.group(1), '%Y%m%d%H%M%S').replace(tzinfo=UTC)
    off = m.group(2) or '+0000'
    return t - dt.timedelta(hours=int(off[:3]), minutes=int(off[0] + off[3:]))


def fetch(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (tv-epg-logos guide builder)'})
            data = urllib.request.urlopen(req, timeout=180).read()
            return gzip.decompress(data) if data[:2] == b'\x1f\x8b' else data
        except Exception as e:
            print('  fetch failed (%s): %s' % (e, url), file=sys.stderr)
            time.sleep(10 * (i + 1))
    return None


def read_programmes(data, wanted):
    """{channel_id: [programme element, ...]} for the wanted channel ids."""
    out = {}
    for ev, el in ET.iterparse(io.BytesIO(data)):
        if el.tag == 'programme':
            c = el.get('channel')
            if c in wanted:
                out.setdefault(c, []).append(el)
            else:
                el.clear()
    return out


def grab_list(channels):
    print('<?xml version="1.0" encoding="UTF-8"?>\n<channels>')
    for c in channels:
        for g in c.get('grab', []):
            print('  <channel site=%s site_id=%s lang=%s xmltv_id=%s>%s</channel>' % (
                quoteattr(g['site']), quoteattr(g['site_id']), quoteattr(g['lang']),
                quoteattr(c['id'] + '@' + g['site']), escape(c['name'])))
    print('</channels>')


def build(channels, sources, grabbed, days, logo_base):
    now = dt.datetime.now(UTC)
    keep_from, keep_to = now - dt.timedelta(hours=6), now + dt.timedelta(days=days)
    cands = {c['id']: [] for c in channels}       # id -> [(source label, [programmes])]

    if grabbed and os.path.exists(grabbed):
        wanted = {c['id'] + '@' + g['site'] for c in channels for g in c.get('grab', [])}
        progs = read_programmes(open(grabbed, 'rb').read(), wanted)
        for k, ps in progs.items():
            cid, site = k.split('@', 1)
            cands[cid].append((site, ps))

    need = {}
    for c in channels:
        for key, sid in c['sources']:
            need.setdefault(key, set()).add(sid)
    for key, ids in need.items():
        print('downloading', key, file=sys.stderr)
        data = fetch(sources[key])
        if not data:
            continue
        progs = read_programmes(data, ids)
        for c in channels:
            for k2, sid in c['sources']:
                if k2 == key and sid in progs:
                    cands[c['id']].append((key, progs[sid]))
        del data

    status = {'built': now.strftime('%Y-%m-%d %H:%M UTC'), 'days_wanted': days, 'channels': {}}
    out = io.StringIO()
    out.write('<?xml version="1.0" encoding="UTF-8"?>\n<tv generator-info-name="tv-epg-logos">\n')
    for c in channels:
        icon = '<icon src=%s/>' % quoteattr(logo_base.rstrip('/') + '/' + c['id'] + '.png') \
            if logo_base and c.get('logo') else ''
        out.write('<channel id=%s><display-name>%s</display-name>%s</channel>\n' % (
            quoteattr(c['id']), escape(c['name']), icon))
    for c in channels:
        best, best_end = None, None
        for label, ps in cands[c['id']]:
            ends = [when(p.get('stop')) for p in ps if when(p.get('stop'))]
            end = max(ends) if ends else None
            if end and end > now and (best_end is None or end > best_end):
                best, best_end = (label, ps), end
        if not best:
            status['channels'][c['id']] = {'source': None, 'days_ahead': 0}
            continue
        label, ps = best
        n, last_end = 0, None
        # sorted by real start time; repeated rows and rows that start inside the
        # previous programme (revised copies) are left out
        for s, e, p in sorted(((when(p.get('start')), when(p.get('stop')), p) for p in ps
                               if when(p.get('start')) and when(p.get('stop'))), key=lambda t: (t[0], t[1])):
            if e < keep_from or s > keep_to or e <= s:
                continue
            if last_end and s < last_end:
                continue
            last_end = e
            p.set('channel', c['id'])
            out.write(ET.tostring(p, encoding='unicode').strip() + '\n')
            n += 1
        ahead = (min(best_end, keep_to) - now).total_seconds() / 86400
        status['channels'][c['id']] = {'source': label, 'days_ahead': round(ahead, 1), 'programmes': n}
    out.write('</tv>\n')
    with gzip.open(os.path.join(ROOT, 'guide.xml.gz'), 'wt', encoding='utf-8') as f:
        f.write(out.getvalue())
    vals = [v['days_ahead'] for v in status['channels'].values()]
    status['summary'] = {
        'channels': len(vals), 'with_listings': sum(v > 0 for v in vals),
        'at_least_4_days': sum(v >= 4 for v in vals), 'under_1_day': sum(v < 1 for v in vals)}
    json.dump(status, open(os.path.join(ROOT, 'status.json'), 'w'), indent=1, sort_keys=True)
    print(json.dumps(status['summary']), file=sys.stderr)


def main():
    a = sys.argv[1:]
    channels = json.load(open(os.path.join(ROOT, 'channels.json'), encoding='utf-8'))
    if a and a[0] == 'grab-list':
        return grab_list(channels)
    opt = lambda k, d=None: a[a.index(k) + 1] if k in a else d
    sources = json.load(open(os.path.join(ROOT, 'sources.json')))
    build(channels, sources, opt('--grabbed'), float(opt('--days', 5)), opt('--logo-base', ''))


if __name__ == '__main__':
    main()
