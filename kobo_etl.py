"""
PNFR Experimental Schools Initiative - build dashboard_data.json from KoboToolbox.

Reads the submissions of the Kobo forms (Tools 01-09, Forms 10A, 10B and 11),
the project school list (schools.csv) and, when available, the learner
proficiency results (cefr_results.csv, from the scoring of Tool 01).
Writes dashboard_data.json, which index.html loads automatically when it
sits in the same folder.

Usage
    pip install requests
    set the environment variables below, then:
    python kobo_etl.py --out dashboard_data.json

Environment variables
    KOBO_URL     e.g. https://kf.kobotoolbox.org  (or the NESA/MINEDUC server)
    KOBO_TOKEN   API token of a data-team account (Account settings > Security)
    KOBO_ASSETS  JSON map of form -> asset uid, e.g.
                 {"10A":"aBc...","10B":"dEf...","11":"...","03":"...","04":"...","07":"...","09":"..."}

Options
    --verified-only  keep only records with Kobo validation status "Approved"
    --public         verified records only, treatment schools only, no study group,
                     no teacher codes: for a dashboard open to the public
    --all-records    with --public: show records as soon as they are submitted,
                     without waiting for approval; records marked "Not approved" stay out

The study group (arm) is read from schools.csv. Keep that file, and the
output, on the data team's side: field users must not see the arm.
"""
import argparse, csv, datetime as dt, json, os, sys
from collections import defaultdict

try:
    import requests
except ImportError:
    requests = None

LEVEL_OF = {**{f'P{i}': 'P' for i in range(1, 7)}, **{f'S{i}': 'S' for i in range(1, 4)}, 'L3': 'T'}
CEFR = ['Below A1', 'A1.1', 'A1', 'A2', 'B1']
SKILLS = ['1', '2', '3', '4']                     # 10A choice codes: listening, speaking, reading, writing
OBJ_SHARE = {'1': .15, '2': .5, '3': .75, '4': .92}  # 10A C2: a few / about half / most / nearly all
READY_SECTIONS = ['sec1', 'sec2', 'sec3', 'sec4', 'sec5', 'sec6', 'sec7', 'sec8']  # Tool 03 A-H
CHECK_SCORE = {'1': 100, '2': 50, '3': 0}         # Tool 03: yes / partial / no (9 = N/A, ignored)
OBS_DOMAINS = [                                   # Tool 04 rubric items, 0-3 (9 = not observed)
    ['o01', 'o02', 'o25', 'o28'], ['o03', 'o04'], ['o05', 'o06', 'o07', 'o08'],
    ['o09', 'o10', 'o11', 'o12', 'o13'], ['o14', 'o15', 'o16', 'o17', 'o18', 'o19', 'o20'],
    ['o21', 'o22', 'o23', 'o24'], ['o26', 'o27']]
CONTAM = [('a07_shared', 'Shared textbooks or materials'), ('a04_staff_other', 'Staff contact with treatment school'),
          ('a06_joint', 'Staff contact with treatment school'), ('a08_learners', 'Learners joined project activities'),
          ('a10_online', 'Access to project online platform'), ('a09_demo', 'Practice shown by inspector or trainer'),
          ('a01_any', 'Other French-related support')]
EXPECTED = {'01': 1, '02': 1, '03': 1, '04': 1, '09': 1}   # per school, per term; 10A/10B are computed by week
TOOL_NAMES = {'01': 'Learner assessment', '02': 'Teacher questionnaire', '03': 'Readiness checklist',
              '04': 'Classroom observation', '06': 'Records review', '09': 'Contamination check',
              '10A': 'Daily lesson form', '10B': 'Weekly review'}


# ---------------------------------------------------------------- input
def kobo_get(asset):
    """All submissions of one form, following pagination."""
    url = f"{os.environ['KOBO_URL'].rstrip('/')}/api/v2/assets/{asset}/data.json?limit=5000"
    head = {'Authorization': f"Token {os.environ['KOBO_TOKEN']}"}
    out = []
    while url:
        r = requests.get(url, headers=head, timeout=120)
        r.raise_for_status()
        js = r.json()
        out += js.get('results', [])
        url = js.get('next')
    return out


def flat(rec):
    """Kobo returns group paths (admin_id/id_part2/school_code). Keep the last part.
    Repeat groups (10B table S, actions) stay as lists of flattened rows."""
    out = {}
    for k, v in rec.items():
        key = k.split('/')[-1]
        if isinstance(v, list) and v and isinstance(v[0], dict) and not k.startswith('_'):
            out[key] = [flat(x) for x in v]
        else:
            out[key] = v
    return out


def approved(r):
    v = r.get('_validation_status') or {}
    return isinstance(v, dict) and v.get('uid') == 'validation_status_approved'


def rejected(r):
    v = r.get('_validation_status') or {}
    return isinstance(v, dict) and v.get('uid') == 'validation_status_not_approved'


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


# Form 11 choice codes -> dashboard keys (English text, translated in index.html)
CPD_LED = {'1': 'Head teacher', '2': 'DOS', '3': 'French teacher of the school', '4': 'Project coach or trainer',
           '5': 'SEO or district officer', '9': 'Other'}
CPD_FOCUS = {'1': 'Lesson planning with the textbook', '2': 'Understanding, vocabulary', '3': 'Speaking, pronunciation',
             '4': 'Reading, writing', '5': 'Assessing learning', '6': 'Learner participation',
             '7': 'Feedback from observations', '8': 'Forms 10A and 10B', '9': 'Other topic'}
CPD_METHOD = {'1': 'Model lesson', '2': 'Peer micro-teaching', '3': 'Textbook or guide study', '4': 'Lesson plan review',
              '5': 'Group discussion', '6': 'Video or audio', '7': 'Observation feedback', '9': 'Other method'}
CPD_PART = {'3': 'High', '2': 'Medium', '1': 'Low'}
CPD_SUP = {'1': 'None', '2': 'Sector or district', '3': 'REB / RTB', '4': 'Project team'}


def load_forms(local_dir=None):
    forms = {}
    if local_dir:                                  # offline test: <dir>/10A.json etc. (Kobo JSON exports)
        for f in os.listdir(local_dir):
            if f.endswith('.json'):
                forms[f[:-5]] = [flat(r) for r in json.load(open(os.path.join(local_dir, f), encoding='utf-8'))]
        return forms
    if requests is None:
        sys.exit('Install requests: pip install requests')
    for form, uid in json.loads(os.environ['KOBO_ASSETS']).items():
        forms[form] = [flat(r) for r in kobo_get(uid)]
        print(f'{form}: {len(forms[form])} submissions')
    return forms


def report(forms, schools_csv, weeks=7, as_of=None):
    """Print, in the GitHub Actions log, why records do or do not reach the dashboard.
    Only counts and SDMS codes are printed: no names, no teacher codes, no answers."""
    known = {r['name'] for r in csv.DictReader(open(schools_csv, encoding='utf-8'))}
    as_of = as_of or dt.date.today()
    first = monday(as_of) - dt.timedelta(days=7 * 19)
    date_field = {'10A': 'lesson_date', '10B': 'week_start', '11': 'session_date'}
    print('\n=== Check: records per form ===')
    for form, recs in sorted(forms.items()):
        if not recs:
            print(f'{form}: no submissions')
            continue
        codes = defaultdict(int)
        for r in recs:
            codes[str(r.get('school_code'))] += 1
        ok = sum(n for c, n in codes.items() if c in known)
        bad = {c: n for c, n in codes.items() if c not in known}
        rej = sum(1 for r in recs if rejected(r))
        line = f'{form}: {len(recs)} submissions, {ok} with a school code from the list, {rej} marked Not approved'
        if 'school_code' not in recs[0]:
            line += ' | WARNING: no field named school_code in this form version'
        print(line)
        if bad:
            print(f'    codes not in the school list: ' + ', '.join(f'{c} ({n})' for c, n in sorted(bad.items())))
        df = date_field.get(form)
        if df:
            if df not in recs[0]:
                print(f'    WARNING: no field named {df} in this form version')
            else:
                old = sum(1 for r in recs if r.get(df) and monday(r[df]) < first)
                new = sum(1 for r in recs if r.get(df) and monday(r[df]) > monday(as_of))
                if new:
                    print(f'    {new} records dated after this week (check the date entered)')
                if old:
                    print(f'    {old} records dated before {first.isoformat()} (outside the 20 weeks shown)')
    print('================================\n')


def monday(d):
    d = dt.date.fromisoformat(str(d)[:10])
    return d - dt.timedelta(days=d.weekday())


def avg(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


# ---------------------------------------------------------------- build
def build(schools_csv, forms, cefr_csv=None, weeks=7, as_of=None, verified_only=False, public=False, all_records=False):
    as_of = as_of or dt.date.today()
    if all_records:
        verified_only = False                    # show records as soon as they are submitted,
        forms = {k: [r for r in v if not rejected(r)] for k, v in forms.items()}   # except those marked "Not approved"
    elif verified_only or public:
        verified_only = True
        forms = {k: [r for r in v if approved(r)] for k, v in forms.items()}
    last_monday = monday(as_of)                                  # current week, so new forms show at once
    dates = [monday(r[f]) for k, f in (('10A', 'lesson_date'), ('10B', 'week_start'))
             for r in forms.get(k, []) if r.get(f)]
    dates = [d for d in dates if d <= last_monday]
    if dates:                                                    # cover the term from the first form, up to 20 weeks
        weeks = max(weeks, min(20, (last_monday - min(dates)).days // 7 + 1))
    week_list = [last_monday - dt.timedelta(days=7 * i) for i in range(weeks - 1, -1, -1)]
    schools = {}
    for r in csv.DictReader(open(schools_csv, encoding='utf-8')):
        lv = [v for k, v in (('Primary', 'P'), ('Lower secondary', 'S'), ('TVET', 'T')) if k in r.get('school_level', '')]
        schools[r['name']] = {
            'code': r['name'], 'name': r['label'].split(' - ', 1)[-1], 'province': r['province'], 'district': r['district'],
            'levels': lv or ['P'], 'arm': int(r['arm'] or 1), 'location': r.get('school_location', ''), 'gps': False,
            'weekly': [], 'support': [], 'cefr': {}, 'readiness': None, 'obs': [0] * len(OBS_DOMAINS),
            'quality': [], 'actions': {'open': 0, 'progress': 0, 'closed': 0}, 'contam': None, 'lastForm': '—'}

    f10a, f10b = forms.get('10A', []), forms.get('10B', [])
    for code, s in schools.items():
        a = [r for r in f10a if r.get('school_code') == code]
        b = [r for r in f10b if r.get('school_code') == code]
        for wk in week_list:
            aw = [r for r in a if r.get('lesson_date') and monday(r['lesson_date']) == wk]
            bw = [r for r in b if r.get('week_start') and monday(r['week_start']) == wk]
            rows = [x for r in bw for x in (r.get('S') or [])]          # 10B: one row per teacher and class
            planned = int(sum(num(x.get('lessons_timetabled')) or 0 for x in rows))
            taught = sum(1 for r in aw if r.get('lesson_held') in ('1', '2'))
            share = avg([OBJ_SHARE.get(r.get('objective_reached')) for r in aw])
            s['weekly'].append({
                'week': wk.isoformat(), 'planned': planned or len(aw), 'taught': taught, 'forms': len(aw),
                'textbook': sum(1 for r in aw if '1' in str(r.get('res', '')).split()),
                'reached': [0, share or 0], 'review': bool(bw),
                'shortened': int(sum(num(x.get('lessons_short')) or 0 for x in rows)),
                'cancelled': int(sum(num(x.get('lessons_cancelled')) or 0 for x in rows)),
                'behind': sum(1 for x in rows if (num(x.get('unit_reached')) or 0) < (num(x.get('unit_planned')) or 0)),
                'classes': len(rows),
                'support': sorted({(r.get('support_topic') or 'Not specified').strip().capitalize()
                                   for r in aw if r.get('support_need') in ('1', '2')}),
                'skills': [sum(1 for r in aw if k in str(r.get('skill', '')).split()) for k in SKILLS]})
        recent = [r for r in a if r.get('lesson_date') and monday(r['lesson_date']) == last_monday]
        s['support'] = sorted({(r.get('support_topic') or 'Not specified').strip().capitalize()
                               for r in recent if r.get('support_need') in ('1', '2')})
        if a:
            s['lastForm'] = dt.date.fromisoformat(max(r['lesson_date'] for r in a)[:10]).strftime('%d %b')

    # GPS captured on any visit (Tools 01-09)
    for form, recs in forms.items():
        for r in recs:
            if r.get('school_code') in schools and (r.get('gps_school') or r.get('geopoint') or (r.get('_geolocation') or [None])[0]):
                schools[r['school_code']]['gps'] = True

    # Tool 03 readiness, latest submission per school
    for r in sorted(forms.get('03', []), key=lambda r: r.get('_submission_time', '')):
        s = schools.get(r.get('school_code'))
        if not s:
            continue
        sec = defaultdict(list)
        for k, v in r.items():
            if k.startswith('i') and k[1:].isdigit() and v in CHECK_SCORE:
                sec[int(k[1:])].append(CHECK_SCORE[v])
        # item numbers -> sections A-H, as in Tool 03 v1.2
        bounds = [(1, 5), (6, 7), (8, 16), (17, 20), (21, 24), (25, 31), (32, 37), (38, 99)]
        s['readiness'] = [round(avg([x for i in range(lo, hi + 1) for x in sec.get(i, [])]) or 0) for lo, hi in bounds]

    # Tool 04 observation, average of all lessons observed
    obs = defaultdict(lambda: [[] for _ in OBS_DOMAINS])
    for r in forms.get('04', []):
        if r.get('school_code') not in schools:
            continue
        for d, items in enumerate(OBS_DOMAINS):
            vals = [int(r[i]) for i in items if str(r.get(i, '')) in ('0', '1', '2', '3')]
            if vals:
                obs[r['school_code']][d].append(sum(vals) / len(vals))
    for code, doms in obs.items():
        schools[code]['obs'] = [round(avg(d) or 0, 1) for d in doms]

    # Tool 09 contamination (section A), latest per control school
    for r in sorted(forms.get('09', []), key=lambda r: r.get('_submission_time', '')):
        s = schools.get(r.get('school_code'))
        if s and s['arm'] == 2:
            hit = next((lab for f, lab in CONTAM if r.get(f) == '1'), None)
            s['contam'] = hit

    # Tool 07 actions and submissions
    for r in forms.get('07', []):
        s = schools.get(r.get('school_code'))
        if s:
            st = {'1': 'open', '2': 'progress', '3': 'closed', '4': 'open'}.get(r.get('b08_status'))
            if st:
                s['actions'][st] += 1
    for code, s in schools.items():
        q = []
        for tool in ['01', '02', '03', '04', '06', '09', '10A', '10B']:
            recs = [r for r in forms.get(tool, []) if r.get('school_code') == code]
            if tool in ('10A', '10B'):
                exp = sum(w['planned'] for w in s['weekly']) if tool == '10A' else (weeks if s['arm'] == 1 else 0)
            else:
                exp = EXPECTED.get(tool, 0)
            q.append({'c': tool, 'exp': exp, 'rec': min(exp, len(recs)) if exp else 0,
                      'ontime': min(exp, len(recs)) if exp else 0,   # TODO: compare _submission_time with the deadline set in Tool 07
                      'pass': None})
        s['quality'] = q

    # Learner proficiency (Tool 01 scoring output): school_code, grade, cefr_band
    if cefr_csv and os.path.exists(cefr_csv):
        cnt = defaultdict(lambda: defaultdict(lambda: [0] * len(CEFR)))
        for r in csv.DictReader(open(cefr_csv, encoding='utf-8')):
            L = LEVEL_OF.get(r['grade'])
            if L and r['school_code'] in schools and r['cefr_band'] in CEFR:
                cnt[r['school_code']][L][CEFR.index(r['cefr_band'])] += 1
        for code, byL in cnt.items():
            schools[code]['cefr'] = {L: [x / sum(v) for x in v] for L, v in byL.items() if sum(v)}

    for s in schools.values():
        if s['readiness'] is None and s['arm'] == 1:
            s['readiness'] = [0] * len(READY_SECTIONS)

    # Form 11: Friday CPD sessions
    cpd = []
    for r in forms.get('11', []):
        code = r.get('school_code')
        if code not in schools:
            continue
        geo = r.get('gps_school') or ''
        acc = num(str(geo).split()[-1]) if geo else None
        cpd.append({'code': code, 'date': str(r.get('session_date') or r.get('_submission_time', ''))[:10],
                    'held': r.get('held') == '1', 'led': CPD_LED.get(r.get('facilitator')),
                    'min': num(r.get('duration')), 'exp': num(r.get('teachers_expected')),
                    'f': num(r.get('att_f')), 'm': num(r.get('att_m')),
                    'part': CPD_PART.get(r.get('participation')), 'sup': CPD_SUP.get(r.get('support')),
                    'gps': acc is not None and 0 < acc <= 25,
                    'focus': [CPD_FOCUS.get(x, 'Other topic') for x in str(r.get('focus') or '').split()],
                    'methods': [CPD_METHOD.get(x, 'Other method') for x in str(r.get('methods') or '').split()]})
    for c in cpd:
        s = schools[c['code']]
        s['lastCpd'] = max(s.get('lastCpd', ''), c['date'])
        if c['gps']:
            s['gps'] = True
    has = {k: len([r for r in v if r.get('school_code') in schools]) for k, v in forms.items()}

    if public:                                   # no study group, no control schools, no teacher codes
        schools = {k: v for k, v in schools.items() if v['arm'] == 1}
        cpd = [c for c in cpd if c['code'] in schools]

    return {'generated': 'kobo', 'asOf': as_of.strftime('%d %B %Y'), 'weeks': [w.strftime('%d %b') for w in week_list],
            'verified': bool(verified_only), 'public': bool(public), 'has': has, 'cpd': cpd,
            'schools': list(schools.values()),
            'pipeline': [
                {'k': 'End-of-unit tests', 'by': 'Teacher, school', 'sys': 'CAMIS where available, else project MIS', 'st': 'Not yet captured', 'c': 'p-warn'},
                {'k': 'Term 1 exam', 'by': 'School', 'sys': 'CAMIS', 'st': 'Via CAMIS API', 'c': 'p-info'},
                {'k': 'Term 2 exam', 'by': 'District', 'sys': 'CAMIS', 'st': 'Via CAMIS API', 'c': 'p-info'},
                {'k': 'Term 3 exam', 'by': 'NESA', 'sys': 'CAMIS', 'st': 'Via CAMIS API', 'c': 'p-info'},
                {'k': 'CAMIS → dashboard API', 'by': 'MINEDUC, NESA', 'sys': 'API to be specified', 'st': 'Not built', 'c': 'p-bad'},
                {'k': 'Baseline proficiency test', 'by': 'Trained assessors (Tool 01)', 'sys': 'Kobo → project database',
                 'st': 'Loaded' if cefr_csv and os.path.exists(cefr_csv) else 'Waiting for scores', 'c': 'p-good'}]}


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--schools', default='schools.csv')
    ap.add_argument('--cefr', default='cefr_results.csv')
    ap.add_argument('--local', help='folder of Kobo JSON exports (10A.json, 10B.json, 03.json...) instead of the API')
    ap.add_argument('--out', default='dashboard_data.json')
    ap.add_argument('--js', default='dashboard_data.js', help='same data as a script, so index.html also works when opened by double-click')
    ap.add_argument('--verified-only', action='store_true', help='keep only records approved in Kobo')
    ap.add_argument('--public', action='store_true', help='verified, treatment schools only, no study group')
    ap.add_argument('--all-records', action='store_true', help='with --public: show records as soon as they are submitted, without waiting for approval (records marked "Not approved" stay out)')
    a = ap.parse_args()
    forms = load_forms(a.local)
    report(forms, a.schools)
    data = build(a.schools, forms, a.cefr, verified_only=a.verified_only, public=a.public, all_records=a.all_records)
    json.dump(data, open(a.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    if a.js:
        open(a.js, 'w', encoding='utf-8').write('window.DASHBOARD_DATA=' + json.dumps(data, ensure_ascii=False) + ';\n')
    print('wrote', a.out, len(data['schools']), 'schools')
