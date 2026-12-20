# PNFR Experimental Schools M&E dashboard (live from Kobo)

Monitoring dashboard for the 45 treatment and 45 control schools, fed by
the Kobo forms that teachers, head teachers and DOS submit every day.
It runs in any web browser. When `dashboard_data.json` (or `dashboard_data.js`)
is present, the banner turns green ("Live data · Kobo") and only real data
are shown; views whose tool has no submission yet say so. Without a data
file, the page shows the clearly labelled simulation.

Logos: MINEDUC and AFD only, built into `index.html`.

### Changes of 20 December 2026
- `kobo_etl.py` now reads Form 10B as one form per school and week, with
  one row per teacher and class (repeat `S`): lessons timetabled, shortened,
  cancelled, units behind.
- New Form 11 (Friday CPD) view: sessions held, attendance, focus, methods,
  participation, support requested, schools that reported.
- `--verified-only` keeps only records with Kobo validation status
  "Approved"; `--public` also drops control schools and the study group.
- `--js` writes `dashboard_data.js`, so `index.html` works by double-click.
- GPS is read from the forms' `gps_school` question (accuracy ≤ 25 m).
- `schools.csv` holds the 45 treatment schools (SDMS codes). Fill `sector`,
  check `school_level` (guessed from the school name) and add the 45 control
  schools with `arm` = 2.
- `.github/workflows/update-dashboard.yml` rebuilds the public dashboard
  every hour and publishes it on GitHub Pages (see the file for the secrets).

**Languages:** English, French and Kinyarwanda. Use the EN / FR / RW switch
at the top right; the choice is remembered in that browser. All texts are
in the `I18N` block at the top of the script in `index.html` (key = English
text). To correct a word, edit it there. The Kinyarwanda texts are a first
translation and should be read by a Kinyarwanda-speaking education officer.

## Files

| File | What it does |
|---|---|
| `index.html` | The dashboard: one file holding the page, styles, code and the three languages. Opens in any browser. |
| `kobo_etl.py` | Pulls submissions from KoboToolbox (Tools 01–09, Forms 10A/10B), joins them with `schools.csv`, computes the indicators and writes `dashboard_data.json`. |
| `schools.csv` | Project school list (same file as for the Kobo forms). Holds the study group (`arm`): data team only. |
| `dashboard_data.json` | Created by `kobo_etl.py`. When it sits next to `index.html`, the dashboard shows real data instead of the simulation. |

## Views and their sources

| View | Main indicators | Source |
|---|---|---|
| Overview | Lessons taught as planned, textbook use, weekly reviews, learners at A1+, forms received on time, items needing a decision | 10A, 10B, 01, 07 |
| Daily classroom | Lessons planned/taught, learners reaching the objective, skills practised, support requested, reporting by school | 10A, 10B |
| Learner assessment | Assessment data flow (end of unit, Term 1 school, Term 2 district, Term 3 NESA, CAMIS link), CEFR levels at baseline, by study group | 01, CAMIS |
| Implementation | Readiness by Tool 03 section, observation scores by domain, project inputs | 03, 04, 02, 06 |
| Data quality | Submissions expected/received/on time by tool, checks passed, actions open/closed | 07 |
| Contamination | Control schools reporting exposure, by type, list to verify | 09 |
| Schools | School list with SDMS code, levels, GPS captured, last Form 10A | schools.csv, all forms |

Filters: province, district, level (P1–P6, S1–S3, TVET L3), period.
The study group is hidden by default and shown only when the data team
ticks "Show study group".

## Run with real data

```bash
pip install requests
export KOBO_TOKEN=xxxxxxxx                        # data-team account token
export KOBO_URL=https://eu.kobotoolbox.org
export KOBO_ASSETS='{"10A":"uid","10B":"uid","11":"uid","03":"uid","04":"uid","07":"uid","09":"uid"}'
python kobo_etl.py --schools schools.csv --cefr cefr_results.csv --out dashboard_data.json --js dashboard_data.js
# public version: add --public (verified records, treatment schools only)
```

Then open `index.html` from a web server in the same folder (for a quick
test: `python -m http.server`, then http://localhost:8000). Browsers block
the data file when the page is opened by double-click.

`cefr_results.csv` (optional) comes from the scoring of Tool 01, one row per
learner: `school_code,grade,cefr_band` with bands Below A1, A1.1, A1, A2, B1.

To test without the API, export each form from Kobo as JSON into a folder
(`10A.json`, `10B.json`, `03.json`...) and run with `--local folder`.

## Still to build for production

1. **CAMIS API.** End-of-term and summative results (Term 1 school, Term 2
   district, Term 3 NESA) to come from CAMIS through an API, not re-entry.
2. **End-of-unit results.** Capture in CAMIS where possible, or add a short
   form to the project MIS.
3. **On-time rule.** `kobo_etl.py` counts every received form as on time.
   Compare `_submission_time` with the deadlines agreed in Tool 07.
4. **Hosting and access.** Host on a NESA or MINEDUC server, with log-in by
   role (school, sector, district, national, data team), in line with Law
   No. 058/2021 on personal data. Only the data team sees the study group.
5. **Scheduling.** Run `kobo_etl.py` every night so the dashboard is never
   more than a day old.
6. **Possible platforms.** The same indicators can be rebuilt in DHIS2,
   Power BI or Superset if the ministry prefers one of these. The
   indicator logic in `kobo_etl.py` stays the same.
