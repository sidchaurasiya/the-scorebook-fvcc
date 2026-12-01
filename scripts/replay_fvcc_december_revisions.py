"""Replay the three verified December FVCC fixture revisions in an isolated checkout.

Inputs are frozen club receipts and the disjoint, reviewed historical projection seed.
"""
from pathlib import Path
import json,sys,csv,hashlib,io,subprocess,os
import pandas as pd
from src.data.match_centre_parser import MatchCentrePayloads,parse_payloads
from scripts import build_club_app_facing_scorecards as cards,build_player_profile_insight_exports as prof,build_season_overview_detail_exports as se,build_hall_of_fame_detail_exports as hof
from scripts.build_fvcc_incremental_refresh import add_first_innings_result_context
from scripts.replace_fvcc_verified_fixtures import replace_projection,equivalent,install_from_accepted
from src.data.fvcc_scorecard_privacy import sanitize_fvcc_scorecard_rows,assert_masked_scorecard_rows_unchanged
from src.utils.player_identity import filter_public_player_rows
from src.ui import layout
import argparse
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--accepted-receipts", type=Path, required=True)
parser.add_argument("--revised-receipts", type=Path, required=True)
parser.add_argument("--historical-seed", type=Path, required=True)
parser.add_argument("--receipt", type=Path, required=True)
args = parser.parse_args()
old, new = args.accepted_receipts, args.revised_receipts
out = Path("clubs/fvcc/data/processed")
J=lambda p:json.loads(p.read_bytes())
sha=lambda b:hashlib.sha256(b).hexdigest()
parent='1ce7e09068edebb78fcaa8978a6669482ebe812e'
def baseline(n):
 return pd.read_csv(io.BytesIO(subprocess.check_output(['git','show',parent+':'+str(out/n)])),dtype=str,keep_default_na=False)
if not __debug__:
 raise RuntimeError("Source gates require normal Python execution")
if subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != parent:
 raise ValueError("Use an isolated checkout of the approved public parent")
ledgers={}
for source,expected in [(old,'ee75e061757fef789fa71fa928b8f4d982cea8bde33c3738ff81933c5be9c234'),(new,'38b252c68c4747b7820f622817b01fb5cbf66c566d59b60d17f98519308a1254')]:
 ledger=source/'source-hashes.json'
 assert sha(ledger.read_bytes())==expected
 ledgers[source]={row['file']:row for row in J(ledger)}
def verify_stored(source,path):
 entry=ledgers[source][str(path.relative_to(source))]
 assert sha(path.read_bytes())==(entry.get('receipt_sha256') or entry['file_sha256'])
 if 'body_sha256' in entry:
  raw=path.with_suffix('.body').read_bytes()
  assert sha(raw)==entry['body_sha256'] and json.loads(raw)==J(path)['payload']
delta=J(new/'delta.json');revisions={k['fixture_id']:k for k in delta['changed_existing_against_frozen_production']}
assert sum(q['checks'] for q in delta['grade_reconciliation'])==1633 and not any(q['aggregate_mismatches'] for q in delta['grade_reconciliation'])
rounds=baseline('season_overview/season_by_round_scorecards.csv').set_index('match_id')
teams=baseline('teams.csv')
ids=set(delta['eligible_match_ids'])
assert len(ids)==21 and set(rounds[rounds.season=='Summer 2026/27'].index)==ids and set(revisions)=={'871e228c-bb79-4057-973d-1a6bcf1953dc','9d32071b-8352-486a-8de4-b6445116fb1e','a95e78f3-f275-4d37-8c9d-3684fd46aa96'}
def derive(src):
 payloads=[]
 for mid in sorted(ids):
  def read(kind):
   p=src/'restricted-source'/f'match={mid}__{kind}.json'
   if not p.exists():return {}
   j=J(p)
   verify_stored(src,p)
   if mid in revisions and kind=='scorecard':assert sha(json.dumps(j['payload'],ensure_ascii=False,sort_keys=True,separators=(',',':')).encode())==revisions[mid]['source_before_sha256' if src==old else 'source_after_sha256']
   return j['payload']
  card=read('scorecard');assert card['id']==mid
  payloads.append(MatchCentrePayloads({},card,{},{}))
 rows=parse_payloads(payloads)
 frames={k:rows[v] for k,v in [('matches','all_matches'),('innings','all_match_innings'),('batting','all_scorecard_batting'),('bowling','all_scorecard_bowling'),('fielding','all_scorecard_fielding')]}
 cardsrc=[p.scorecard for p in payloads]
 matches=frames['matches']=add_first_innings_result_context(frames['matches'],cardsrc)
 for col,source in [('source_team_ids','fvcc_team_id'),('season','season'),('season_id','season_id')]:
  matches[col]=matches.match_id.map(rounds[source])
 captains={}
 for card in cardsrc:
  mid=card['id'];own,=[t for t in card['teams'] if t['id']==rounds.loc[mid,'fvcc_team_id']]
  if mid in revisions:assert sum('Captain' in (p.get('roles') or []) for p in own['players'])<=1
  captains[mid]=prof.scorecard_team_captain_name(own)
 matches['club_captain_name']=matches.match_id.map(captains)
 bow=filter_public_player_rows(prof.prepare_bowling(frames,club_id='fvcc'),club_id='fvcc')
 fdata=frames['fielding'].copy()
 # Parser's run_outs is the inclusive official total. prepare_fielding expects
 # exclusive unassisted and assisted components. Validate before adapting.
 total=pd.to_numeric(fdata.run_outs).fillna(0);assisted=pd.to_numeric(fdata.assisted_run_outs).fillna(0)
 assert (total>=assisted).all()
 fdata['run_outs']=total-assisted
 fld=filter_public_player_rows(prof.prepare_fielding({**frames,'fielding':fdata},club_id='fvcc'),club_id='fvcc')
 bat=filter_public_player_rows(prof.prepare_batting(frames,club_id='fvcc'),club_id='fvcc')
 tables={}
 for k,fn in [('batting',cards.build_batting_rows),('bowling',cards.build_bowling_rows),('fielding',cards.build_fielding_rows)]:
  z=fn(frames[k],matches,set(teams.team_id),club_id='fvcc')
  z=sanitize_fvcc_scorecard_rows(z,club_id='fvcc',discipline=k)
  tables['all_seasons_scorecard_'+k+'.csv']=z[z.match_id.isin(revisions)].copy()
 tables['player_profile/performance_breakdown_by_dimension.csv']=prof.build_performance_breakdown(pd.DataFrame(),bow,fld,pd.DataFrame())
 tables['season_overview/scorecard_bowling_milestones_by_scope.csv']=se.build_scorecard_bowling(frames,club_id='fvcc')
 tables['hall_of_fame/player_bowling_milestones.csv']=hof.build_player_bowling_milestones(bow)
 tables['player_profile/recent_form_bowling.csv']=prof.build_recent_form_bowling(bow)
 tables['hall_of_fame/scorecard_record_links.csv']=hof.build_scorecard_record_links(bat,bow)
 tables['season_overview/season_by_round_scorecards.csv']=se.build_season_by_round(frames,club_id='fvcc')
 return tables
before, after = derive(old), derive(new)
updates = {}
for kind in ('batting','bowling','fielding'):
 n=f'all_seasons_scorecard_{kind}.csv';a,b=before[n],after[n];stored=baseline(n)
 for mid in revisions:
  assert_masked_scorecard_rows_unchanged(a[a.match_id.eq(mid)],b[b.match_id.eq(mid)])
 fields=[k for k in stored.columns if k not in ('season','match_id','player_id','player_name','public_scorecard_row_key')]
 # Only named partitions can change; preserve authentic anonymous rows exactly.
 a=a[a.player_id.notna() & a.player_id.ne('')];b=b[b.player_id.notna() & b.player_id.ne('')]
 updates[n]=replace_projection(stored,a,b,['match_id','player_id'],fields)
for kind in ('bowling','fielding'):
 n='all_seasons_'+kind+'.csv';stored=baseline(n);result=stored.copy()
 for tid in {v['team_id'] for v in revisions.values()}:
  def stats(src):
   p=src/'post-cutoff-aggregate-evidence'/f'aggregate-{tid}-{kind}.json'
   verify_stored(src,p)
   j=J(p)['payload']
   return {x['id']:x['statistics'] for x in (j if isinstance(j,list) else j['participants'])}
  left,right=map(stats,(old,new))
  for pid in left.keys()&right.keys():
   fields=[k for k in left[pid].keys()&right[pid].keys()&set(stored.columns) if k.startswith(kind) and not equivalent(left[pid][k],right[pid][k])]
   if not fields:continue
   mask=(result.team_id==tid)&(result.player_id==pid)&(result.season=='Summer 2026/27')
   if mask.sum()!=1:raise ValueError('Changed grade lacks one accepted participant')
   i=result.index[mask][0]
   for k in fields:
    oldval,newval=left[pid][k],right[pid][k]
    if not equivalent(result.at[i,k],oldval):
     if k in ('bowlingAverage','bowlingStrikeRate','bowlingEconomyRate'):continue
     raise ValueError('Published grade differs from accepted source for '+k)
    result.at[i,k]='' if newval is None else str(newval)
   if kind=='bowling':
    runs,balls,wickets=[float(result.at[i,k] or 0) for k in ('bowlingRuns','bowlingBalls','bowlingWickets')]
    for k,v,den in [('bowlingAverage',runs,wickets),('bowlingStrikeRate',balls,wickets),('bowlingEconomyRate',6*runs,balls)]:
     result.at[i,k]=str(v/den) if den else ''
 updates[n]=result
bowfile='all_seasons_scorecard_bowling.csv'
def bowling_ids(f):
 return {(str(r.match_id),str(r.player_id)) for r in f.itertuples() if r.match_id in revisions}
changed_ids={p for _,p in bowling_ids(before[bowfile])^bowling_ids(after[bowfile])};assert len(changed_ids)==2
bowlrows=baseline('all_seasons_bowling.csv')
canonical=set(bowlrows[bowlrows.player_id.isin(changed_ids)].canonical_player_id)
assert len(canonical)==2
def with_history(frame,name,keys,perf):
 seed_path=args.historical_seed/Path(name).name
 expected={'player_bowling_milestones.csv': '6bbbe337fb861e8f90d74d25f8529da5151aa1eb20e9bfd576006a6cea3619bf', 'performance_breakdown_by_dimension.csv': '85f59b6668a198648b15d9d6bf63a592a6cf1171527b8961a36bd236e2e399a9'}
 assert sha(seed_path.read_bytes())==expected[seed_path.name]
 seed=pd.read_csv(seed_path,low_memory=False)
 if perf:seed=seed[seed.discipline.eq('Bowling')]
 seed=seed[seed.canonical_player_id.isin(canonical)].set_index(keys,drop=False)
 selected=frame[frame.canonical_player_id.isin(canonical)].set_index(keys,drop=False)
 assert seed.index.is_unique and selected.index.is_unique
 rows=[]
 for k in set(seed.index)|set(selected.index):
  history=seed.loc[k].copy() if k in seed.index else None
  current=selected.loc[k].copy() if k in selected.index else None
  if history is not None and current is not None:
   for f in ('matches','balls_bowled','runs_against','wickets','three_wicket_innings','five_wicket_innings','ten_wicket_matches','wides','no_balls'):
    if f in current and pd.notna(current[f]):
     assert pd.notna(history[f]),'Missing frozen historic counter '+f
     current[f]=float(history[f])+float(current[f])
   current['bbi']=prof.best_bbi_from_labels(pd.Series([history['bbi'],current['bbi']]))
   if perf:
    for f,total,den,kfactor in [('bowl_avg','runs_against','wickets',1),('bowl_sr','balls_bowled','wickets',1),('eco','runs_against','balls_bowled',6)]:
     current[f]=prof.divide_or_none(current[total]*kfactor,current[den])
    current['extras_pct']=layout.calculate_extras_pct(current['no_balls'],current['wides'],current['balls_bowled'])
   else:
    w,rr=hof.parse_bbi(current['bbi']);current['bbi_wickets_sort']=w;current['bbi_runs_sort']=rr
  rows.append((current if current is not None else history).to_dict())
 return pd.DataFrame(rows)
for n,keys in [('player_profile/performance_breakdown_by_dimension.csv',['canonical_player_id','discipline','dimension','breakdown_label']),
 ('season_overview/scorecard_bowling_milestones_by_scope.csv',['canonical_player_id','season_id','team_id','grade_id']),
 ('hall_of_fame/player_bowling_milestones.csv',['canonical_player_id']),
 ('player_profile/recent_form_bowling.csv',['canonical_player_id','match_id']),
 ('hall_of_fame/scorecard_record_links.csv',['mode','canonical_player_id','match_id']),
 ('season_overview/season_by_round_scorecards.csv',['match_id'])]:
 stored=baseline(n);a,b=before[n],after[n]
 fields=[k for k in stored if k in a and k in b and k not in keys+['canonical_player_name','display_player_name','player_key']]
 if n.startswith('player_profile/performance'):
  fields=[k for k in fields if k not in ('discipline','breakdown_label','dimension_order')]
  z=replace_projection(stored,with_history(a[a.discipline.eq('Bowling')],n,keys,True),with_history(b[b.discipline.eq('Bowling')],n,keys,True),keys,fields,only_ids=canonical)
  cols=['catches','run_outs','stumpings','dismissals']
  updates[n]=replace_projection(z,a[a.discipline.eq('Fielding')],b[b.discipline.eq('Fielding')],keys,cols,additive=cols)
 elif n.startswith('season_overview/season_by_round'):
  updates[n]=replace_projection(stored,a,b,keys,['best_bowler'])
 elif 'scorecard_record_links' in n:
  a=a[a.match_id.isin(revisions)&a['mode'].eq('bowling')];b=b[b.match_id.isin(revisions)&b['mode'].eq('bowling')]
  updates[n]=replace_projection(stored,a,b,keys,fields,only_ids=canonical)
 elif n.startswith('hall_of_fame/player_bowling'):
  updates[n]=replace_projection(stored,with_history(a,n,keys,False),with_history(b,n,keys,False),keys,fields,only_ids=canonical)
 else:updates[n]=replace_projection(stored,a,b,keys,fields,only_ids=canonical)
def store(updates):
 hashes={}
 for name,frame in updates.items():
  oldframe=baseline(name);buf=frame.to_csv(index=False).encode()
  if frame.equals(oldframe):continue
  dest=out/name;original=subprocess.check_output(['git','show',parent+':'+str(dest)]);install_from_accepted(dest,original,buf);hashes[name]=sha(buf)
 return hashes
projection=store(updates)
version = out / 'metadata/fvcc_data_version.json'
original = subprocess.check_output(['git', 'show', parent + ':' + str(version)])
doc = json.loads(original)
doc['verified_fixture_replacement'] = {
    'match_ids': sorted(revisions),
    'source_manifest_sha256': delta['source_hash_manifest_sha256'],
    'source_cutoff': delta['observed_cutoff_aedt'],
    'eligible_fixture_count': len(ids),
    'new_fixtures': 0,
}
doc['cutoff_melbourne'] = delta['observed_cutoff_aedt']
doc['cutoff_utc'] = delta['observed_cutoff_utc']
doc['latest_refresh_timestamp'] = delta['observed_cutoff_utc']
doc['generated_app_facing_data_version'] = delta['observed_cutoff_utc']
doc['new_match_ids'] = []
install_from_accepted(version, original, (json.dumps(doc, indent=2) + '\n').encode())
args.receipt.write_text(json.dumps({'fixture_count':len(ids),'retired_and_replaced':sorted(revisions),'files':projection,'actual_appearances_delta':0},indent=2))
