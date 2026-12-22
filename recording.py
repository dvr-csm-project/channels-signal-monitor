"""Recording protection. All DVR writes are guarded by persisted ownership and settings."""
import hashlib
import json
import math
import time
import uuid
import logging

TERMINAL = {'would_trash','trashed','retained','review','collision','uncertain'}


def init(db):
    with db() as c:
        c.execute('''CREATE TABLE IF NOT EXISTS recording_protection (
            dvr TEXT NOT NULL, original_id TEXT NOT NULL, data TEXT NOT NULL,
            updated REAL NOT NULL, PRIMARY KEY(dvr,original_id))''')


def load(db, dvr=None):
    with db() as c:
        if dvr is None:
            rows=c.execute('SELECT data FROM recording_protection ORDER BY updated DESC').fetchall()
        else:
            rows=c.execute('SELECT data FROM recording_protection WHERE dvr=? ORDER BY updated DESC',(dvr,)).fetchall()
    return [json.loads(r[0]) for r in rows]


def persist(db, p):
    p['updated']=time.time()
    with db() as c:
        c.execute('INSERT OR REPLACE INTO recording_protection VALUES (?,?,?,?)',
                  (p['dvr'],p['original_id'],json.dumps(p),p['updated']))


def set_state(db,p,state,reason):
    if p.get('state') != state or p.get('reason') != reason:
        p.update(state=state,reason=reason)
        persist(db,p)
        logging.info('Recording protection %s: %s — %s',p['original_id'],state,reason)


def number(x):
    return type(x) in (int,float) and math.isfinite(x)


def failed(job):
    return any(job.get(k) for k in ('Skipped','Failed','Dead','Error'))


def future_jobs(jobs, settings, now):
    for j in jobs:
        if not isinstance(j,dict) or failed(j): continue
        chs=j.get('Channels'); title=j.get('Name'); start=j.get('Time'); duration=j.get('Duration')
        if not isinstance(chs,list) or len(chs)!=1 or chs[0] not in settings['channels']: continue
        if not isinstance(title,str) or not title.strip() or title.lower().endswith('_backup'): continue
        if not isinstance(j.get('ID'),str) or not j['ID'] or j.get('FileID') or j.get('Channel'): continue
        if type(start) is not int or type(duration) is not int or not 0<duration<=86400 or start<=now: continue
        a=j.get('Airing') or {}
        if not isinstance(a,dict) or a.get('Channel')!=chs[0] or a.get('Source') not in ('tms','manual'): continue
        if str(a.get('SeriesID','')).startswith('manual/backup/'): continue
        yield j


def pair(dvr,j,settings):
    ch=j['Channels'][0]; fb=settings['channels'][ch]; a=j['Airing']
    title=j['Name']+'_backup'
    group=hashlib.sha256(str(a.get('SeriesID') or j['Name']).encode()).hexdigest()[:20]
    return dict(dvr=dvr,original_id=j['ID'],backup_id=f"{j['Time']-60}-ch{fb}",
                backup_start=j['Time']-60,
                backup_duration=j['Duration']+60,
                title=j['Name'],original_airing_title=a.get('Title'),original_program=a.get('ProgramID'),backup_title=title,channel=ch,fallback=fb,start=j['Time'],duration=j['Duration'],
                marker='Channels Signal Monitor backup '+uuid.uuid4().hex,
                group='manual/backup/'+ch+'/'+group,
                state='intent',reason='Backup creation intent saved; awaiting DVR confirmation',
                threshold=settings['recording_threshold'],auto_trash_at_creation=settings['recording_auto_trash'],
                relaxed_at_creation=settings.get('recording_relaxed',False),
                original_file='',backup_file='',original_device='',backup_device='',min_quality=None)


def backup_start(p):
    return p.get('backup_start',p['start'])


def backup_duration(p):
    return p.get('backup_duration',p['duration'])


def backup_overlap(j,p):
    if p['fallback'] not in (j.get('Channels') or []):
        return False
    if failed(j):
        return False
    start=j.get('Time')
    duration=j.get('Duration')
    if type(start) is not int or type(duration) is not int or duration<=0:
        return True
    return (
        start < backup_start(p)+backup_duration(p)
        and start+duration > backup_start(p)
    )


def backup_payload(p):
    return {'Name':p['backup_title'],'Time':backup_start(p),'Duration':backup_duration(p),'Channels':[p['fallback']],
            'Airing':{'Source':'manual','Channel':p['fallback'],'Time':backup_start(p),'Duration':backup_duration(p),
                      'Title':p['backup_title'],'Summary':p['marker'],'SeriesID':p['group']}}


def owned_job(j,p):
    if not isinstance(j,dict): return False
    a=j.get('Airing') or {}
    return (j.get('ID')==p['backup_id'] and j.get('Name')==p['backup_title'] and j.get('Channels')==[p['fallback']]
            and j.get('Time')==backup_start(p) and j.get('Duration')==backup_duration(p) and a.get('Source')=='manual'
            and a.get('Title')==p['backup_title'] and a.get('Summary')==p['marker'] and a.get('SeriesID')==p['group']
            and a.get('Channel')==p['fallback'])


def original_job(j,p):
    return (isinstance(j,dict) and j.get('ID')==p['original_id'] and j.get('Name')==p['title']
            and j.get('Time')==p['start'] and j.get('Duration')==p['duration'] and j.get('Channels')==[p['channel']])


def numeric_id(x):
    return isinstance(x,str) and x.isascii() and x.isdigit() and 0<len(x)<=24


def file_identity(f,p,backup=False):
    if not isinstance(f,dict): return False
    prefix='backup' if backup else 'original'; ch=p['fallback' if backup else 'channel']
    a=f.get('Airing') or {}
    if not isinstance(a,dict): return False
    ok=(f.get('ID')==p[prefix+'_file'] and f.get('JobID')==p[prefix+'_id'] and f.get('ChannelNumber')==ch
        and f.get('JobTime')==(backup_start(p) if backup else p['start'])
        and f.get('JobDuration')==(backup_duration(p) if backup else p['duration'])
        and a.get('Channel')==ch and isinstance(f.get('Path'),str) and bool(f['Path'])
        and (not p.get(prefix+'_device') or f.get('DeviceID')==p[prefix+'_device']))
    if not backup:
        ok=ok and (not p.get('original_airing_title') or a.get('Title')==p['original_airing_title']) and (not p.get('original_program') or a.get('ProgramID')==p['original_program'])
    if backup:
        ok=ok and a.get('Source')=='manual' and a.get('Title')==p['backup_title'] and a.get('Summary')==p['marker'] and a.get('SeriesID')==p['group'] and f.get('GroupID')==p['group']
    return ok


def duration_ok(f,p,backup=False,relaxed=False):
    expected=backup_duration(p) if backup else p['duration']
    actual=f.get('Duration')

    if not number(actual) or actual<=0:
        return False

    shortfall=expected-actual

    if shortfall<=5:
        return True

    if backup or not relaxed or shortfall>15:
        return False

    a=f.get('Airing') or {}
    program_start=a.get('Time')
    program_duration=a.get('Duration')
    created=f.get('CreatedAt')

    if not all(number(v) for v in
               (program_start,program_duration,created)):
        return False

    if program_duration<=0:
        return False

    program_end=program_start+program_duration
    scheduled_end=p['start']+p['duration']

    # Require valid padding and estimated program coverage.
    # Allow for timestamp rounding with a safety margin.
    return (
        p['start']<=created
        and p['start']<=program_start
        and program_end<=scheduled_end
        and created<=program_start-5
        and created+actual>=program_end+5
    )


def complete(f,p,backup=False,relaxed=False):
    return (f.get('Completed') is True and f.get('Processed') is True and not f.get('Deleted')
            and duration_ok(f,p,backup,relaxed)
            and number(f.get('FileSize')) and f['FileSize']>0 and bool(f.get('Checksum')))


def zero_errors(x):
    return isinstance(x,dict) and all(number(x.get(k)) and x[k]==0 for k in ('Max','Sum','BadCount'))


def evaluation(original,backup,p,threshold,relaxed=False):
    """Only return eligible when every required final integrity check is present."""
    if not file_identity(original,p) or not file_identity(backup,p,True): return False,'Recording ownership or identity could not be verified',None
    if original['ID']==backup['ID'] or original['Path'].replace('\\','/').casefold()==backup['Path'].replace('\\','/').casefold() or original.get('GroupID')==backup.get('GroupID'):
        return False,'Original and backup are not demonstrably separate',None
    relaxed = relaxed is True and p.get('relaxed_at_creation') is True
    if not duration_ok(original,p,False,relaxed):
        actual=original.get('Duration')
        if number(actual):
            return False,f'Primary recording duration check failed: {p["duration"]-actual:.1f}s shortfall',None
        return False,'Primary recording duration missing or invalid',None
    if not duration_ok(backup,p,True):
        return False,'Backup recording duration check failed',None
    if not complete(original,p,False,relaxed) or not complete(backup,p,True):
        return False,'Recording incomplete, unprocessed, deleted or missing integrity metadata',None
    duration_exception=p['duration']-original['Duration']>5
    s=original.get('SignalStats') or {}; buf=original.get('BufferStats') or {}; q=s.get('SNQ') or {}; seq=s.get('SEQ') or {}
    mn=q.get('Min') if number(q.get('Min')) and 0<=q['Min']<=100 else None
    if mn is None: return False,'Missing or invalid minimum signal quality',None
    if mn<=threshold:
        return False,f'Minimum quality {mn}% at or below {threshold}%',mn
    if seq.get('Min')!=100:
        return False,'Symbol quality below 100% or missing',mn

    # Require at least 95% of expected recording samples.
    expected=max(1,math.ceil(p['duration']/2*0.95))
    for k in ('SNQ','SEQ','SS','TSERR','NETERR','Grade','NetworkGrade','SignalGrade','StreamGrade'):
        x=s.get(k) or {}
        if type(x.get('GoodCount')) is not int or x['GoodCount']<expected or type(x.get('BadCount')) is not int or x['BadCount']!=0:
            return False,f'Insufficient samples or errors in {k}',mn
    for k in ('TSERR','NETERR','STREAMTIMEOUT','DVRBUF','DVRDROP'):
        if not zero_errors(s.get(k)): return False,f'Errors or missing statistics in {k}',mn
    for k in ('BufferDrop',):
        x=buf.get(k)
        if not zero_errors(x) or not number(x.get('GoodCount')) or x['GoodCount']<expected: return False,f'Buffer drops or missing samples in {k}',mn
    if number(q.get('Sum')) and number(q.get('GoodCount')) and q['GoodCount']>0:
        p['avg_quality']=round(q['Sum']/(q['GoodCount']+q.get('BadCount',0)),1)
    if duration_exception:
        return True,f'Relaxed protection: {p["duration"]-original["Duration"]:.1f}s duration shortfall; padding and other checks passed',mn
    return True,'Original complete; quality, symbol, error and coverage checks passed',mn


class Monitor:
    def __init__(self,app): self.app=app
    def jobs(self,url):
        raw=self.app.get_json(url+'/dvr/jobs')
        if not isinstance(raw,list) or any(not isinstance(j,dict) or not isinstance(j.get('ID'),str) for j in raw): raise ValueError('Invalid DVR jobs response')
        jobs={j['ID']:j for j in raw}
        if len(jobs)!=len(raw): raise ValueError('Duplicate DVR job IDs')
        return jobs
    def current(self,settings,trash=False):
        s=self.app.STATE['settings']
        return bool(self.app.TOKEN and s==settings and s['recording_enabled'] and (not trash or s['recording_auto_trash']))
    def create(self,p,settings):
        # Never retry an ambiguous POST; persist intent first. Recheck the schedule before writing.
        a=self.app; url=p['dvr']
        with a.LOCK:
            if not self.current(settings): return
            jobs=self.jobs(url); j=jobs.get(p['original_id'])
            if not original_job(j,p) or failed(j) or j.get('FileID') or j.get('Channel') or backup_start(p)<=time.time()+10: return
            if p['backup_id'] in jobs or any(backup_overlap(other,p) for other in jobs.values()) or any(type(other.get('Time')) is int and other['Time']//60==backup_start(p)//60 and str(other.get('Name','')).casefold()==p['backup_title'].casefold() for other in jobs.values()):
                set_state(a.db,p,'collision','Overlapping recording or backup ID collision; no changes made'); return
            persist(a.db,p)
            try:
                a.get_json(url+'/dvr/jobs/new','POST',backup_payload(p))
            except Exception as e:
                # A timed-out request may have succeeded. Do not repeat it.
                logging.warning('Backup POST outcome uncertain for %s: %s',p['original_id'],e)
            try:
                found=self.jobs(url).get(p['backup_id'])
                if owned_job(found,p): set_state(a.db,p,'scheduled','Backup job confirmed')
                elif found: set_state(a.db,p,'collision','Backup ID exists but ownership did not match; no changes made')
            except Exception: pass
    def inspect(self,p,jobs,settings,now):
        a=self.app; url=p['dvr']; end=p['start']+p['duration']
        if p['state'] in TERMINAL: return
        orig=jobs.get(p['original_id']); back=jobs.get(p['backup_id'])
        if p['state']=='intent':
            if owned_job(back,p): set_state(a.db,p,'scheduled','Backup job confirmed after reconciliation')
            elif back or now>end+120: set_state(a.db,p,'uncertain','Backup scheduling could not be verified; no deletion') ; return
            else: return
        if (orig and not original_job(orig,p)) or (back and not owned_job(back,p)):
            set_state(a.db,p,'review','Scheduled job identity changed; no deletion'); return
        if (orig and failed(orig)) or (back and failed(back)):
            set_state(a.db,p,'retained','Original or backup job reports failure, skip or error'); return
        changed=False
        for prefix,j in (('original',orig),('backup',back)):
            if not j: continue
            fid=j.get('FileID'); device=j.get('DeviceID')
            if numeric_id(fid):
                old=p.get(prefix+'_file')
                if old and old!=fid: set_state(a.db,p,'review','Recording file ID changed; no deletion'); return
                if not old: p[prefix+'_file']=fid; changed=True
            if device and not p.get(prefix+'_device'): p[prefix+'_device']=device; changed=True
            if device and p.get(prefix+'_device')!=device: set_state(a.db,p,'review','Recording source changed; no deletion'); return
        if changed: persist(a.db,p)
        if now<end:
            if p['original_file'] or p['backup_file']: set_state(a.db,p,'recording','Recording in progress; no deletion permitted')
            return
        if not numeric_id(p.get('original_file')) or not numeric_id(p.get('backup_file')):
            if now>end+7200: set_state(a.db,p,'retained','Could not establish both file IDs; no deletion')
            else: set_state(a.db,p,'waiting','Awaiting both recording file IDs')
            return
        if p['original_file']==p['backup_file']: set_state(a.db,p,'review','File ID collision; no deletion'); return
        try:
            original=a.get_json(url+'/dvr/files/'+p['original_file']); backup=a.get_json(url+'/dvr/files/'+p['backup_file'])
        except Exception:
            if now>end+7200: set_state(a.db,p,'retained','File metadata unavailable; no deletion')
            return
        if not file_identity(original,p) or not file_identity(backup,p,True):
            set_state(a.db,p,'review','File identity or backup ownership mismatch; no deletion'); return
        if p['state']=='trash_pending':
            if backup.get('Deleted') is True: set_state(a.db,p,'trashed','Trash confirmed after restart or interrupted request')
            else: set_state(a.db,p,'review','Previous Trash request not confirmed; no automatic retry')
            return
        if original.get('Deleted') or backup.get('Deleted'):
            set_state(a.db,p,'review','A recording was already deleted; no changes made'); return
        if original.get('Completed') is not True or backup.get('Completed') is not True or original.get('Processed') is not True or backup.get('Processed') is not True:
            if now>end+7200: set_state(a.db,p,'retained','Completion or post-processing not confirmed; no deletion')
            else: set_state(a.db,p,'waiting','Waiting for both recordings to complete and process')
            return
        # No deletion of previously evaluated dry-run results. Threshold can only become more conservative mid-recording.
        threshold=max(p['threshold'],settings['recording_threshold'])
        ok,reason,mn=evaluation(original,backup,p,threshold,settings.get('recording_relaxed',False)); p['min_quality']=mn; p['effective_threshold']=threshold
        p['backup_bytes']=backup.get('FileSize',0)
        if not ok: set_state(a.db,p,'retained',reason); return
        if not p['auto_trash_at_creation'] or not settings['recording_auto_trash']:
            set_state(a.db,p,'would_trash','Original passed all checks; automatic Trash disabled for this pair'); return
        # Re-read exact files immediately before deletion. Never delete by title, group or channel.
        with a.LOCK:
            if not self.current(settings,trash=True): return
            freshjobs=self.jobs(url)
            jo=freshjobs.get(p['original_id']); jb=freshjobs.get(p['backup_id'])
            if (jo and (not original_job(jo,p) or failed(jo) or jo.get('FileID')!=p['original_file'])) or (jb and (not owned_job(jb,p) or failed(jb) or jb.get('FileID')!=p['backup_file'])):
                set_state(a.db,p,'review','Job changed before Trash; no deletion'); return
            dvr_status=a.get_json(url+'/dvr'); activity=dvr_status.get('activity'); trash=(dvr_status.get('trash') or {}).get('after')
            if not isinstance(activity,dict): raise ValueError('Invalid activity')
            try: trash_days=int(trash)
            except (TypeError,ValueError): trash_days=0
            if trash_days<=0: set_state(a.db,p,'retained','DVR Trash retention is not confirmed positive; no deletion'); return
            if '0-job-'+p['original_id'] in activity or '0-job-'+p['backup_id'] in activity: return
            original=a.get_json(url+'/dvr/files/'+p['original_file']); backup=a.get_json(url+'/dvr/files/'+p['backup_file'])
            ok,reason,mn=evaluation(original,backup,p,threshold,settings.get('recording_relaxed',False))
            if not ok: set_state(a.db,p,'retained',reason); return
            set_state(a.db,p,'trash_pending','Verified backup; Trash request intent persisted. '+reason)
            try:
                result=a.get_json(url+'/dvr/files/'+p['backup_file'],'DELETE')
                if file_identity(result,p,True) and result.get('Deleted') is True and number(result.get('DeleteScheduledFor')) and result['DeleteScheduledFor']>time.time()*1000:
                    set_state(a.db,p,'trashed','Backup moved to DVR Trash; original kept. '+reason)
                else: logging.warning('Trash response not confirmed for %s',p['backup_id'])
            except Exception as e: logging.warning('Trash request outcome uncertain: %s',e)
    def tick(self,settings,now=None):
        a=self.app; now=time.time() if now is None else now; url=a.dvr_url(settings)
        if not a.TOKEN or not settings['recording_enabled']: return []
        jobs=self.jobs(url); existing=load(a.db,url); owned={p['original_id'] for p in existing}
        for p in existing:
            if p['state'] not in TERMINAL:
                try: self.inspect(p,jobs,settings,now)
                except Exception as e: logging.warning('Recording inspection deferred for %s: %s',p['original_id'],e)
        candidates=sorted(future_jobs(jobs.values(),settings,now),key=lambda j:j['Time'])
        for j in candidates:
            if j['ID'] in owned or j['Time']-now>settings['recording_lead']*60 or j['Time']-now<75: continue
            try: self.create(pair(url,j,settings),settings)
            except Exception as e: logging.warning('Backup scheduling deferred for %s: %s',j['ID'],e)
        return [{'id':j['ID'],'title':j['Name'],'start':j['Time'],'duration':j['Duration'],'channel':j['Channels'][0],'fallback':settings['channels'][j['Channels'][0]]} for j in candidates[:30]]
