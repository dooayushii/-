import unittest,tempfile,os,sys,json,io,time,sqlite3,zipfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import server as s
class Client:
 def __init__(self):self.cookie=''
 def request(self,path,data=None,method=None):
  raw=json.dumps(data or {}).encode();res={}
  env={'PATH_INFO':'/api/'+path,'REQUEST_METHOD':method or ('POST' if data is not None else 'GET'),'QUERY_STRING':'','CONTENT_LENGTH':str(len(raw)),'CONTENT_TYPE':'application/json','wsgi.input':io.BytesIO(raw),'HTTP_HOST':'localhost','HTTP_COOKIE':self.cookie,'wsgi.url_scheme':'http'}
  def start(status,headers):
   res['status']=int(status.split()[0]);res['headers']=dict(headers)
   if 'Set-Cookie' in res['headers']:self.cookie=res['headers']['Set-Cookie'].split(';')[0]
  raw=b''.join(s.app(env,start));res['raw']=raw
  try:res.update(json.loads(raw))
  except:pass
  return res
 def ok(self,path,d=None):
  r=self.request(path,d)
  assert r.get('ok'),(path,r)
  return r['data']
class SystemTest(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();s.DB_PATH=str(Path(self.tmp.name)/'test.db');os.environ['ADMIN_PASSWORD']='AdminPass123';s.init()
  self.admin=Client();self.admin.ok('login',{'phone':'19900000000','password':'AdminPass123'})
  self.teacher=self.register('13800000001','王老师','teacher');self.admin.ok('admin/user',{'id':2,'action':'approve'});self.teacher.ok('login',{'phone':'13800000001','password':'Password123'})
  self.a=self.register('13800000002','小明','student');self.b=self.register('13800000003','小红','student');self.parent=self.register('13800000004','李家长','parent')
  self.teacher.ok('class/create',{'name':'三年级一班'});self.cl=self.teacher.ok('state')['classes'][0]
  for x in (self.a,self.b):x.ok('class/join',{'code':self.cl['code']})
 def tearDown(self):self.tmp.cleanup()
 def register(self,phone,name,role):
  c=Client();c.ok('register',{'phone':phone,'name':name,'role':role,'password':'Password123'})
  if role!='teacher':c.ok('login',{'phone':phone,'password':'Password123'})
  return c
 def create_assignment(self,subjective=False):
  self.teacher.ok('question/save',{'text':'2 + 3 = ?','answer':'5','type':'subjective' if subjective else 'fill','points':10})
  q=self.teacher.ok('state')['questions'][0]
  self.teacher.ok('paper/create',{'name':'测试卷','ids':[q['id']],'minutes':10,'redo':True})
  p=self.teacher.ok('state')['papers'][0]
  self.teacher.ok('assignment/publish',{'paper_id':p['id'],'class_id':self.cl['id'],'deadline':time.time()+3600})
  return max(x['id'] for x in self.teacher.ok('state')['assignments'])
 def test_registration_unique_and_roles(self):
  self.assertFalse(Client().request('register',{'phone':'13800000002','password':'Password123','role':'student','name':'重名'})['ok'])
  self.assertFalse(Client().request('register',{'phone':'123','password':'Password123','role':'student','name':'甲'})['ok'])
  t=self.register('13800000009','新教师','teacher');self.assertTrue(t.request('login',{'phone':'13800000009','password':'Password123'})['ok'])
  self.assertFalse(self.a.request('class/create',{'name':'越权班级'})['ok'])
 def test_binding_and_isolation(self):
  u=self.a.ok('state')['user'];self.parent.ok('bind',{'code':u['binding_code']})
  self.assertFalse(self.parent.request('report',{'student_id':u['id']})['ok'])
  b=self.teacher.ok('state')['bindings'][0];self.teacher.ok('bind/review',{'id':b['id'],'status':'approved'})
  self.assertEqual(self.parent.ok('state')['user']['display_name'],'小明的家长')
  self.parent.ok('report',{'student_id':u['id']});self.assertFalse(self.parent.request('report',{'student_id':self.b.ok('state')['user']['id']})['ok'])
 def test_assignment_grade_idempotency(self):
  aid=self.create_assignment();at=self.a.ok('attempt/start',{'assignment_id':aid});detail=self.a.ok('attempt/get',at)
  self.assertNotIn('answer',detail['questions'][0]);q=detail['questions'][0]['id']
  self.a.ok('attempt/save',dict(at,answers={str(q):'5'}));self.assertEqual(self.a.ok('attempt/get',at)['answers'][str(q)],'5')
  result=self.a.ok('attempt/submit',dict(at,answers={str(q):'5'}));self.assertEqual(result['score'],10)
  balance=self.a.ok('state')['user']['balance'];self.assertFalse(self.a.request('attempt/submit',dict(at,answers={str(q):'5'}))['ok']);self.assertEqual(balance,self.a.ok('state')['user']['balance'])
  self.assertFalse(self.b.request('attempt/get',at)['ok']);self.assertFalse(self.parent.request('attempt/get',at)['ok'])
 def test_wrong_and_redo(self):
  aid=self.create_assignment();a=self.a.ok('attempt/start',{'assignment_id':aid});self.a.ok('attempt/submit',dict(a,answers={'1':'0'}))
  r=self.a.ok('report',{});self.assertEqual(len(r['wrongs']),1);w=r['wrongs'][0];redo=self.a.ok('attempt/start',{'wrong_ids':[w['id']]});self.a.ok('attempt/submit',dict(redo,answers={'1':'5'}));self.a.ok('wrong/master',{'id':w['id'],'mastered':1})
  self.assertEqual(self.a.ok('report',{})['wrongs'][0]['mastered'],1)
 def test_subjective(self):
  aid=self.create_assignment(True);a=self.a.ok('attempt/start',{'assignment_id':aid});self.a.ok('attempt/submit',dict(a,answers={'1':'5'}));self.assertEqual(self.a.ok('attempt/get',a)['status'],'pending')
  self.teacher.ok('attempt/grade',dict(a,scores={'0':10},comment='很棒'));self.assertEqual(self.a.ok('attempt/get',a)['score'],10)
  self.assertFalse(self.teacher.request('attempt/grade',dict(a,scores={'0':10}))['ok'])
 def test_expiry(self):
  a=self.a.ok('attempt/start',{'count':1})
  with s.db() as c:c.execute('UPDATE attempts SET deadline=? WHERE id=?',(time.time()-1,a['id']))
  r=self.a.ok('attempt/get',a);self.assertEqual(r['status'],'submitted')
 def test_wish_refund_earned(self):
  uid=self.a.ok('state')['user']['id'];code=self.a.ok('state')['user']['binding_code'];self.parent.ok('bind',{'code':code});bid=self.teacher.ok('state')['bindings'][0]['id'];self.teacher.ok('bind/review',{'id':bid,'status':'approved'})
  self.a.ok('checkin',{});self.assertFalse(self.a.request('checkin',{})['ok']);self.a.ok('wish/create',{'name':'一本书','description':'想读童话'})
  wid=self.a.ok('wishes')[0]['id'];self.parent.ok('wish/action',{'id':wid,'action':'approve','cost':5});self.a.ok('wish/action',{'id':wid,'action':'redeem'});self.assertEqual(self.a.ok('state')['user']['balance'],0)
  self.assertFalse(self.a.request('wish/action',{'id':wid,'action':'redeem'})['ok'])
  self.a.ok('wish/action',{'id':wid,'action':'cancel'});u=self.a.ok('state')['user'];self.assertEqual((u['balance'],u['earned']),(5,5));self.assertFalse(self.a.request('wish/action',{'id':wid,'action':'cancel'})['ok'])
 def test_pk_room_real_two_players(self):
  r=self.a.ok('room/create',{'count':2,'minutes':1});v=self.a.ok('room/get',r);self.assertEqual(len(v['players']),1)
  self.assertEqual(self.b.ok('room/join',{'code':v['code']})['id'],r['id']);self.a.ok('room/ready',r);self.b.ok('room/ready',r)
  with s.db() as c:c.execute('UPDATE rooms SET starts=? WHERE id=?',(time.time()-1,r['id']));qs=json.loads(s.one(c,'SELECT questions FROM rooms WHERE id=?',(r['id'],))['questions'])
  view=self.a.ok('room/get',r);self.assertNotIn('answer',view['questions'][0]);self.assertEqual(view['questions'],self.b.ok('room/get',r)['questions'])
  for q in qs:
   feedback=self.a.ok('room/answer',dict(r,question_id=q['id'],answer=q['answer']))['last_feedback'];self.assertTrue(feedback['correct']);self.assertEqual(feedback['standard_answer'],q['answer'])
  for q in qs:self.b.ok('room/answer',dict(r,question_id=q['id'],answer='-999'))
  view=self.a.ok('room/get',r);self.assertEqual(view['status'],'finished');self.assertEqual(view['winner_id'],self.a.ok('state')['user']['id']);self.assertEqual(self.a.ok('state')['user']['balance'],15)
  self.a.ok('room/get',r);self.assertEqual(self.a.ok('state')['user']['balance'],15);self.assertEqual(len(self.b.ok('report',{})['wrongs']),2)
 def test_match_cancel_and_disconnect(self):
  r=self.a.ok('room/match',{'count':1});other=self.b.ok('room/match',{'count':1});self.assertEqual(r,other)
  self.a.ok('room/ready',r);self.b.ok('room/ready',r)
  with s.db() as c:c.execute('UPDATE players SET heartbeat=? WHERE room_id=? AND user_id=?',(time.time()-40,r['id'],self.b.ok('state')['user']['id']))
  self.assertEqual(self.a.ok('room/get',r)['reason'],'玩家掉线，对局终止');self.assertEqual(self.a.ok('state')['user']['balance'],3)
 def test_exports_and_backup(self):
  aid=self.create_assignment();a=self.a.ok('attempt/start',{'assignment_id':aid});self.a.ok('attempt/submit',dict(a,answers={'1':'5'}))
  z=self.teacher.request('export');self.assertEqual(z['status'],200)
  with zipfile.ZipFile(io.BytesIO(z['raw'])) as f:self.assertIn('xl/worksheets/sheet1.xml',f.namelist())
  backup=self.admin.request('backup');self.assertTrue(backup['raw'].startswith(b'SQLite format 3'))
  self.assertFalse(self.a.request('backup')['ok'])
 def test_password_logout_and_security(self):
  self.a.ok('password',{'old':'Password123','password':'NewPassword123'});self.assertEqual(self.a.request('state')['status'],401);self.a.ok('login',{'phone':'13800000002','password':'NewPassword123'});self.a.ok('logout',{});self.assertEqual(self.a.request('state')['status'],401)
  self.assertFalse(self.teacher.request('class/create?name=x',None)['ok'])
 def test_game_generation_and_exact_fractions(self):
  for game in ['24点','比大小','找规律','单位换算']:
   qs=s.generate({'count':30,'difficulty':'简单','topic':'整数加减'},game)
   for q in qs:
    if game=='24点':self.assertTrue(s.correct(q,q['explanation'].replace('参考算式：','').replace('−','-')))
    else:self.assertTrue(s.correct(q,q['answer']))
  self.assertEqual(s.norm('0.5'),s.norm('1/2'))
  self.assertFalse(s.correct({'type':'24','numbers':[1,2,3,4]},'24'))
  self.assertFalse(s.correct({'type':'24','numbers':[1,2,3,4]},'__import__("os").system("echo x")'))
 def test_init_repeat_and_snapshots(self):
  s.init();aid=self.create_assignment();q=self.teacher.ok('state')['questions'][0];self.teacher.ok('question/delete',{'id':q['id']})
  a=self.a.ok('attempt/start',{'assignment_id':aid});self.assertEqual(len(self.a.ok('attempt/get',a)['questions']),1)
 def test_withdrawal_and_all_submitted(self):
  aid=self.create_assignment();a=self.a.ok('attempt/start',{'assignment_id':aid});self.teacher.ok('assignment/withdraw',{'id':aid})
  self.assertFalse(self.a.request('attempt/submit',dict(a,answers={'1':'5'}))['ok'])
  self.assertFalse(self.b.request('attempt/start',{'assignment_id':aid})['ok'])
  aid=self.create_assignment()
  for who in (self.a,self.b):
   a=who.ok('attempt/start',{'assignment_id':aid});who.ok('attempt/submit',dict(a,answers={'1':'5'}))
  self.assertFalse(self.teacher.request('assignment/withdraw',{'id':aid})['ok'])
 def test_room_full_expiry_and_leave(self):
  r=self.a.ok('room/create',{'count':1});v=self.a.ok('room/get',r);self.b.ok('room/join',{'code':v['code']});self.a.ok('room/leave',r)
  self.assertEqual(self.b.ok('room/get',r)['status'],'closed')
  r=self.a.ok('room/match',{'count':1})
  with s.db() as c:c.execute('UPDATE rooms SET expires=? WHERE id=?',(time.time()-1,r['id']))
  self.assertEqual(self.a.ok('room/get',r)['status'],'closed')
 def test_insufficient_points_and_dictionary(self):
  self.assertFalse(self.a.request('dictionary',{'kind':'年级','value':'恶意'})['ok'])
  self.admin.ok('dictionary',{'kind':'难度','value':'挑战'})
  self.assertTrue(any(d['value']=='挑战' for d in self.a.ok('state')['dicts']))
  self.a.ok('wish/create',{'name':'小礼物','description':'认真学习'})
  w=self.a.ok('wishes')[0]
  with s.db() as c:c.execute("UPDATE wishes SET status='approved',cost=50 WHERE id=?",(w['id'],))
  self.assertFalse(self.a.request('wish/action',{'id':w['id'],'action':'redeem'})['ok'])
  self.assertEqual(self.a.ok('state')['user']['balance'],0)
 def test_single_question_feedback_locks_answer(self):
  aid=self.create_assignment();a=self.a.ok('attempt/start',{'assignment_id':aid});q=self.a.ok('attempt/get',a)['questions'][0]
  self.assertNotIn('answer',q)
  f=self.a.ok('attempt/check',dict(a,question_id=q['id'],answer='0'));self.assertFalse(f['correct']);self.assertEqual(f['standard_answer'],'5')
  replay=self.a.ok('attempt/check',dict(a,question_id=q['id'],answer='5'));self.assertEqual(replay['answer'],'0')
  saved=self.a.ok('attempt/save',dict(a,answers={str(q['id']):'5'}));self.assertEqual(saved['answers'][str(q['id'])],'0');self.assertEqual(saved['checks'][0]['standard_answer'],'5')
  self.assertFalse(self.b.request('attempt/check',dict(a,question_id=q['id'],answer='5'))['ok'])
  final=self.a.ok('attempt/submit',dict(a,answers={str(q['id']):'5'}));self.assertEqual(final['score'],0);self.assertEqual(len(self.a.ok('report',{})['wrongs']),1)
 def test_single_question_order_and_resume(self):
  a=self.a.ok('attempt/start',{'count':3});qs=self.a.ok('attempt/get',a)['questions']
  self.assertFalse(self.a.request('attempt/check',dict(a,question_id=qs[1]['id'],answer='3'))['ok'])
  with s.db() as c:raw=json.loads(s.one(c,'SELECT questions FROM attempts WHERE id=?',(a['id'],))['questions'])
  f=self.a.ok('attempt/check',dict(a,question_id=qs[0]['id'],answer=raw[0]['answer']));self.assertTrue(f['correct'])
  resume=self.a.ok('attempt/get',a);self.assertEqual(len(resume['checks']),1);self.assertEqual(resume['checks'][0]['answer'],raw[0]['answer']);self.assertNotIn('answer',resume['questions'][1])
  for q in raw[1:]:self.a.ok('attempt/check',dict(a,question_id=q['id'],answer=q['answer']))
  final=self.a.ok('attempt/submit',dict(a,answers={}));self.assertEqual(final['accuracy'],100)
 def test_subjective_feedback_and_expired_check(self):
  aid=self.create_assignment(True);a=self.a.ok('attempt/start',{'assignment_id':aid});q=self.a.ok('attempt/get',a)['questions'][0]
  f=self.a.ok('attempt/check',dict(a,question_id=q['id'],answer='12÷3=4'));self.assertIsNone(f['correct']);self.assertIsNone(f['standard_answer']);self.assertEqual(f['explanation'],'')
  self.a.ok('attempt/submit',dict(a,answers={}));self.assertEqual(self.a.ok('attempt/get',a)['status'],'pending')
  a=self.b.ok('attempt/start',{'count':1})
  with s.db() as c:c.execute('UPDATE attempts SET deadline=? WHERE id=?',(time.time()-1,a['id']))
  f=self.b.ok('attempt/check',dict(a,question_id=1,answer='3'));self.assertTrue(f['ended'])
 def test_migration_keeps_existing_records(self):
  aid=self.create_assignment();a=self.a.ok('attempt/start',{'assignment_id':aid})
  with s.db() as c:c.execute('DROP TABLE question_checks')
  s.init();self.assertEqual(self.a.ok('attempt/get',a)['id'],a['id'])
 def test_teacher_migration_and_locked_account(self):
  t=self.register('13800000009','旧教师','teacher')
  with s.db() as c:c.execute("UPDATE users SET approved=0,locked=1 WHERE phone='13800000009'")
  s.init()
  with s.db() as c:
   u=s.one(c,"SELECT * FROM users WHERE phone='13800000009'");self.assertEqual(u['approved'],1);self.assertEqual(u['locked'],1)
  self.assertFalse(t.request('login',{'phone':'13800000009','password':'Password123'})['ok'])
 def test_streak_state(self):
  self.assertEqual(self.a.ok('state')['streak'],0);self.assertFalse(self.a.ok('state')['checked_today'])
  self.a.ok('checkin',{});self.assertEqual(self.a.ok('state')['streak'],1);self.assertTrue(self.a.ok('state')['checked_today'])
if __name__=='__main__':unittest.main(verbosity=2)
