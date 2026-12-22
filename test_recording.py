import unittest, tempfile, time, copy, json, os
from unittest.mock import patch
import app, recording as r

class Protection(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.settings=copy.deepcopy(app.DEFAULT); self.settings.update(recording_enabled=True,recording_auto_trash=True,channels={'9.1':'870'})
        self.ctx=[patch.object(app,'DATA',self.tmp.name),patch.object(app,'TOKEN','test'),patch.dict(app.STATE,settings=self.settings)]
        for c in self.ctx: c.start(); self.addCleanup(c.stop)
        app.init(); self.settings=app.STATE['settings']; self.url=app.dvr_url(self.settings); self.m=r.Monitor(app); self.now=int(time.time()); self.start=self.now+120
        self.job={'ID':f'{self.start}-ch9.1','Name':'News','Time':self.start,'Duration':120,'Channels':['9.1'],'Channel':'','FileID':'','DeviceID':'','Airing':{'Source':'tms','Title':'News','Channel':'9.1','SeriesID':'123','ProgramID':'SH123'},'Failed':False,'Skipped':False,'Dead':False,'Error':''}
        self.jobs={self.job['ID']:copy.deepcopy(self.job)}; self.files={}; self.posts=[]; self.deletes=[]; self.trash_days='1'; self.active={}; self.post_raises=False
        self.mock=patch.object(app,'get_json',self.api); self.mock.start(); self.addCleanup(self.mock.stop)
    def api(self,url,method='GET',body=None):
        path=url.removeprefix(self.url)
        if path=='/dvr/jobs' and method=='GET': return copy.deepcopy(list(self.jobs.values()))
        if path=='/dvr/jobs/new' and method=='POST':
            self.posts.append(body); j=copy.deepcopy(body); j.update(ID=f"{j['Time']}-ch{j['Channels'][0]}",Channel='',FileID='',DeviceID=''); self.jobs[j['ID']]=j
            if self.post_raises: raise TimeoutError('simulated post timeout')
            return j
        if path=='/dvr': return {'activity':self.active,'trash':{'after':self.trash_days}}
        if path.startswith('/dvr/files/'):
            fid=path.rsplit('/',1)[-1]
            if method=='DELETE': self.deletes.append(fid); self.files[fid].update(Deleted=True,DeleteScheduledFor=(self.now+86400)*1000)
            return copy.deepcopy(self.files[fid])
        raise AssertionError((path,method))
    def schedule(self):
        self.m.tick(self.settings,self.now); return r.load(app.db,self.url)[0]
    def fixture(self):
        p=self.schedule(); o=self.jobs[p['original_id']]; b=self.jobs[p['backup_id']]; o.update(FileID='10001',Channel='9.1',DeviceID='TUNER');b.update(FileID='10002',Channel='870',DeviceID='M3U');
        def stat(mn=0,mx=0,sum_=0,n=60): return {'Min':mn,'Max':mx,'Sum':sum_,'GoodCount':n,'BadCount':0}
        stats={k:stat() for k in ('TSERR','NETERR','STREAMTIMEOUT','DVRBUF','DVRDROP','Grade','NetworkGrade','SignalGrade','StreamGrade')};stats.update(SNQ=stat(95,100,5880),SEQ=stat(100,100,6000),SS=stat(99,100,5999))
        for j in (o,b):
            fid=j['FileID'];self.files[fid]={'ID':fid,'JobID':j['ID'],'GroupID':j['Airing']['SeriesID'],'Path':j['Name']+'.mpg','ChannelNumber':j['Channel'],'DeviceID':j['DeviceID'],'Airing':j['Airing'],'JobTime':j['Time'],'JobDuration':j['Duration'],'Duration':j['Duration']+0.3,'Completed':True,'Processed':True,'FileSize':50000,'Checksum':'hash'+fid,'SignalStats':stats.copy(),'BufferStats':{'BufferDrop':stat()}}
        self.m.tick(self.settings,self.start+1); return r.load(app.db,self.url)[0]
    def finish(self): self.m.tick(self.settings,self.start+121);return r.load(app.db,self.url)[0]
    def test_01_schedule_once(self):
        p=self.schedule();self.assertEqual(p['state'],'scheduled');self.assertEqual(self.posts[0]['Name'],'News_backup');self.m.tick(self.settings,self.now+5);self.assertEqual(len(self.posts),1)
    def test_02_disabled(self):
        self.settings['recording_enabled']=False;self.m.tick(self.settings,self.now);self.assertEqual(self.posts,[])
    def test_03_collision(self):
        j=copy.deepcopy(self.job);j.update(ID=f'{self.start}-ch870',Name='Existing recording',Channels=['870']);self.jobs[j['ID']]=j
        self.assertEqual(self.schedule()['state'],'collision');self.assertEqual(self.posts,[])
    def test_04_timeout_reconciles(self):
        self.post_raises=True;self.assertEqual(self.schedule()['state'],'scheduled');self.m.tick(self.settings,self.now+1);self.assertEqual(len(self.posts),1)
    def test_05_good_trash(self):
        self.fixture();p=self.finish();self.assertEqual(p['state'],'trashed');self.assertEqual(self.deletes,['10002']);self.assertFalse(self.files['10001'].get('Deleted'))
    def test_06_low_signal_retained(self):
        self.fixture();self.files['10001']['SignalStats']['SNQ']['Min']=60;self.assertEqual(self.finish()['state'],'retained');self.assertEqual(self.deletes,[])
    def test_07_missing_stats(self):
        self.fixture();self.files['10001']['SignalStats'].pop('SNQ');self.assertEqual(self.finish()['state'],'retained');self.assertEqual(self.deletes,[])
    def test_08_symbol(self):
        self.fixture();self.files['10001']['SignalStats']['SEQ']['Min']=99;self.assertEqual(self.finish()['state'],'retained');self.assertEqual(self.deletes,[])
    def test_09_test_mode_never_retroactive(self):
        self.settings['recording_auto_trash']=False;self.fixture();self.assertEqual(self.finish()['state'],'would_trash');self.settings['recording_auto_trash']=True;self.finish();self.assertEqual(self.deletes,[])
    def test_10_wrong_owner(self):
        self.fixture();self.files['10002']['Airing']['Summary']='not owned';self.assertEqual(self.finish()['state'],'review');self.assertEqual(self.deletes,[])
    def test_11_incomplete(self):
        self.fixture();self.files['10001']['Completed']=False;self.assertEqual(self.finish()['state'],'waiting');self.assertEqual(self.deletes,[])
    def test_12_restart_persists(self):
        self.fixture();app.init();self.settings=app.STATE['settings'];self.m=r.Monitor(app);self.assertEqual(self.finish()['state'],'trashed');self.assertEqual(len(self.posts),1)
    def test_13_missing_samples(self):
        self.fixture();self.files['10001']['SignalStats']['SNQ']['GoodCount']=1;self.assertEqual(self.finish()['state'],'retained');self.assertEqual(self.deletes,[])
    def test_14_no_trash_retention(self):
        self.fixture();self.trash_days='0';self.assertEqual(self.finish()['state'],'retained');self.assertEqual(self.deletes,[])
    def test_15_in_progress(self):
        p=self.fixture();self.active['0-job-'+p['original_id']]='Recording';self.finish();self.assertEqual(self.deletes,[])
    def test_16_existing_v11_settings(self):
        old={k:v for k,v in self.settings.items() if not k.startswith('recording_')};old.update(enabled=True,threshold=59);app.save_settings(old);app.init();self.assertTrue(app.STATE['settings']['enabled']);self.assertEqual(app.STATE['settings']['threshold'],59);self.assertFalse(app.STATE['settings']['recording_enabled']);self.assertFalse(app.STATE['settings']['recording_auto_trash'])
    def test_17_switches_independent(self):
        self.settings['enabled']=False;self.fixture();self.assertEqual(self.finish()['state'],'trashed')
    def test_18_id_collision(self):
        p=self.fixture();self.jobs[p['backup_id']]['FileID']='10001';self.assertEqual(self.finish()['state'],'review');self.assertEqual(self.deletes,[])
    def test_19_error(self):
        self.fixture();self.files['10001']['SignalStats']['TSERR']['Max']=1;self.assertEqual(self.finish()['state'],'retained');self.assertEqual(self.deletes,[])
    def test_20_short_duration(self):
        self.fixture();self.files['10001']['Duration']=100;self.assertEqual(self.finish()['state'],'retained');self.assertEqual(self.deletes,[])
    def test_21_lost_jobs_after_completion(self):
        self.fixture();self.jobs={};self.assertEqual(self.finish()['state'],'trashed');self.assertEqual(self.deletes,['10002'])
    def test_22_disabled_trash_after_creation(self):
        self.fixture();self.settings['recording_auto_trash']=False;self.assertEqual(self.finish()['state'],'would_trash');self.assertEqual(self.deletes,[])

    def test_23_earlier_backup_window(self):
        p=self.schedule(); self.assertEqual(p['backup_start'],self.start-60)
        self.assertEqual(p['backup_duration'],180)
        self.assertEqual(p['backup_start']+p['backup_duration'],self.start+120)
        self.assertEqual(self.posts[0]['Time'],self.start-60)
        self.assertEqual(self.posts[0]['Duration'],180)
    def test_24_late_schedule_skipped(self):
        self.m.tick(self.settings,self.start-70); self.assertEqual(self.posts,[])
    def test_25_overlapping_fallback_skipped(self):
        j=copy.deepcopy(self.job);j.update(ID='other',Time=self.start-90,Name='Other',Channels=['870'])
        self.jobs['other']=j; self.assertEqual(self.schedule()['state'],'collision'); self.assertEqual(self.posts,[])
    def test_26_short_backup_retained(self):
        self.fixture();self.files['10002']['Duration']=170
        self.assertEqual(self.finish()['state'],'retained'); self.assertEqual(self.deletes,[])
    def padding_fixture(self):
        self.settings['recording_relaxed']=True
        self.job['Airing'].update(Time=self.start+20,Duration=80)
        self.jobs[self.job['ID']]=copy.deepcopy(self.job)
        self.fixture(); f=self.files['10001'];f.update(CreatedAt=self.start+11,Duration=108.4)
        return f
    def test_27_duration_exception_trash(self):
        self.padding_fixture();p=self.finish();self.assertEqual(p['state'],'trashed');self.assertIn('duration shortfall',p['reason']);self.assertEqual(self.deletes,['10002'])
    def test_28_duration_and_symbol_error(self):
        f=self.padding_fixture();f['SignalStats']['SEQ']['Min']=99
        self.assertEqual(self.finish()['state'],'retained');self.assertEqual(self.deletes,[])
    def test_29_duration_and_tserr(self):
        f=self.padding_fixture();f['SignalStats']['TSERR'].update(Initial=0,Last=15,Max=15,Sum=15,GoodCount=59,BadCount=1)
        self.assertEqual(self.finish()['state'],'retained');self.assertEqual(self.deletes,[])
    def test_30_duration_and_quality_error(self):
        f=self.padding_fixture();f['SignalStats']['SNQ'].update(Initial=100,Last=100,Min=0,Max=100,Sum=5900,GoodCount=59,BadCount=1)
        self.assertEqual(self.finish()['state'],'retained');self.assertEqual(self.deletes,[])
    def test_31_duration_current_strict(self):
        self.padding_fixture();self.settings['recording_relaxed']=False
        self.assertEqual(self.finish()['state'],'retained');self.assertEqual(self.deletes,[])

if __name__=='__main__': unittest.main()
