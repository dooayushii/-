"""数学乐园：标准库 WSGI + SQLite。所有成绩、权限和积分由服务器处理。"""
import os,json,sqlite3,secrets,hashlib,hmac,time,random,re,ast,io,zipfile,csv,html
from pathlib import Path
from fractions import Fraction
from datetime import datetime,timezone,timedelta
from http.cookies import SimpleCookie
from wsgiref.simple_server import make_server,WSGIServer,WSGIRequestHandler
from socketserver import ThreadingMixIn
from question_generator import generate_questions, TOPICS, DIFFICULTIES
BASE=Path(__file__).resolve().parent
DB_PATH=os.environ.get('MATH_DB',str(BASE/'data'/'math.db'))
TZ=timezone(timedelta(hours=8))
class Error(Exception):
 def __init__(self,msg,status=400):self.msg,self.status=msg,status

def db():
 c=sqlite3.connect(DB_PATH,timeout=20);c.row_factory=sqlite3.Row;c.execute('PRAGMA foreign_keys=ON');return c

def password(p,salt=None):
 salt=salt or secrets.token_hex(16)
 return salt+':'+hashlib.pbkdf2_hmac('sha256',p.encode(),salt.encode(),260000).hex()

def verify(p,stored):return hmac.compare_digest(password(p,stored.split(':')[0]),stored)
def dumps(x):return json.dumps(x,ensure_ascii=False)
def one(c,q,args=()):
 r=c.execute(q,args).fetchone();return dict(r) if r else None
def rows(c,q,args=()):return [dict(x) for x in c.execute(q,args)]
def need(x,msg='参数不正确'):
 if not x:raise Error(msg)
def integer(v,lo=1,hi=100):
 try:n=int(v)
 except (ValueError,TypeError):raise Error('请输入整数')
 need(lo<=n<=hi,f'数值必须在{lo}至{hi}之间');return n
def text(v,n=500):
 need(isinstance(v,str) and bool(v.strip()) and len(v)<=n,'文字为空或过长');return v.strip()
def log(c,u,a):c.execute('INSERT INTO logs(user_id,action) VALUES(?,?)',(u,a))
def public(u):return {k:v for k,v in u.items() if k not in ('password',)}
def role(u,*rs):need(u['role'] in rs,'无权执行此操作')
def badge(c,uid):
 u=one(c,'SELECT * FROM users WHERE id=?',(uid,))
 count=one(c,"SELECT COUNT(*) n FROM attempts WHERE student_id=? AND status='submitted'",(uid,))['n']
 for name,ok in [('初次启航',count>=1),('练习小达人',count>=10),('积分小明星',u['earned']>=100),('坚持七天',one(c,'SELECT COUNT(*) n FROM checkins WHERE user_id=?',(uid,))['n']>=7)]:
  if ok:c.execute('INSERT OR IGNORE INTO badges VALUES(?,?)',(uid,name))
def credit(c,uid,delta,reason,event):
 if one(c,'SELECT id FROM ledger WHERE user_id=? AND event=?',(uid,event)):return False
 u=one(c,'SELECT balance FROM users WHERE id=?',(uid,));need(u and u['balance']+delta>=0,'积分不足')
 c.execute('UPDATE users SET balance=balance+?,earned=earned+? WHERE id=?',(delta,max(0,delta) if not event.startswith('refund:') else 0,uid))
 c.execute('INSERT INTO ledger(user_id,delta,reason,event) VALUES(?,?,?,?)',(uid,delta,reason,event));badge(c,uid);return True

def init():
 Path(DB_PATH).parent.mkdir(parents=True,exist_ok=True)
 with db() as c:
  c.executescript((BASE/'schema.sql').read_text())
  # 取消教师注册审核，兼容旧版待审核账号；仍保留锁定状态。
  c.execute("UPDATE users SET approved=1 WHERE role='teacher' AND approved=0")
  for kind,vals in [('年级',['一年级','二年级','三年级','四年级','五年级','六年级']),('知识点',['整数','整数加减','表内乘除','四则混合','小数','分数','比大小']),('难度',['简单','中等','困难'])]:
   for v in vals:c.execute('INSERT OR IGNORE INTO dictionaries(kind,value) VALUES(?,?)',(kind,v))
  if not one(c,"SELECT id FROM users WHERE role='admin'"):
   p=os.environ.get('ADMIN_PASSWORD') or secrets.token_urlsafe(10)
   c.execute('INSERT INTO users(phone,password,name,role) VALUES(?,?,?,?)',(os.environ.get('ADMIN_PHONE','19900000000'),password(p),'管理员','admin'))
   print('初始管理员：',os.environ.get('ADMIN_PHONE','19900000000'),'密码：',p,flush=True)
  c.commit();c.execute('PRAGMA journal_mode=WAL')

def question_payload(c,ids):
 out=[]
 for i in ids:
  q=one(c,'SELECT * FROM questions WHERE id=? AND deleted=0',(i,));need(q,'题目不存在');out.append(q)
 return out

def safe_questions(qs):return [{k:v for k,v in q.items() if k not in ('answer','explanation','solution')} for q in qs]
def norm(a):
 a=str(a).strip().replace(' ','').replace('＝','=').replace('，',',').replace('−','-').replace('－','-')
 try:return Fraction(a)
 except (ValueError,ZeroDivisionError):return a.lower()
def evaluate(expr):
 need(isinstance(expr,str) and len(expr)<=120,'算式过长')
 try:t=ast.parse(expr.replace('×','*').replace('÷','/').replace('−','-'),mode='eval')
 except SyntaxError:raise Error('算式格式错误')
 nums=[]
 def walk(n):
  if isinstance(n,ast.Constant) and type(n.value)==int and 0<=n.value<=100:nums.append(n.value);return Fraction(n.value)
  if isinstance(n,ast.BinOp) and isinstance(n.op,(ast.Add,ast.Sub,ast.Mult,ast.Div)):
   a,b=walk(n.left),walk(n.right)
   if isinstance(n.op,ast.Add):return a+b
   if isinstance(n.op,ast.Sub):return a-b
   if isinstance(n.op,ast.Mult):return a*b
   need(b!=0,'不能除以零');return a/b
  raise Error('只支持数字、四则运算和括号')
 return walk(t.body),nums

def correct(q,a):
 if q.get('type')=='24':
  try:r,nums=evaluate(str(a));return r==24 and sorted(nums)==sorted(q['numbers'])
  except Error:return False
 return norm(a)==norm(q['answer'])

def rule(data):
 topic=data.get('topic','整数');difficulty=data.get('difficulty','简单')
 need(topic in TOPICS,'不支持的口算类型');need(difficulty in DIFFICULTIES,'不支持的难度')
 return {'topic':topic,'difficulty':difficulty,'count':integer(data.get('count',10),1,30),'minutes':integer(data.get('minutes',5),1,60)}

def generate(r,game=None):
 try:return generate_questions(r,game)
 except ValueError as exc:raise Error(str(exc)) from exc

def visible_student(c,u,sid):
 if u['role']=='student':return u['id']==sid
 if u['role']=='admin':return True
 if u['role']=='parent':return bool(one(c,"SELECT id FROM bindings WHERE parent_id=? AND student_id=? AND status='approved'",(u['id'],sid)))
 return bool(one(c,'SELECT m.student_id FROM members m JOIN classes cl ON m.class_id=cl.id WHERE cl.teacher_id=? AND m.student_id=?',(u['id'],sid)))
def own_class(c,u,cid):
 cl=one(c,'SELECT * FROM classes WHERE id=?',(cid,));need(cl and cl['teacher_id']==u['id'],'无班级权限');return cl

def assignment_access(c,u,aid):
 a=one(c,'SELECT a.*,p.questions,p.minutes,p.redo FROM assignments a JOIN papers p ON a.paper_id=p.id WHERE a.id=?',(aid,))
 need(a and not a['withdrawn'],'作业不存在或已撤回');need(one(c,'SELECT * FROM members WHERE class_id=? AND student_id=?',(a['class_id'],u['id'])),'不属于该班级')
 targets=json.loads(a['targets']);need(not targets or u['id'] in targets,'此作业未布置给你');return a

def mark(c,at,answers,timeout=False):
 need(at['status']=='doing','答卷已经提交')
 qs=json.loads(at['questions']);results=[];score=0;pending=False
 for q in qs:
  a=answers.get(str(q['id']),'');manual=q.get('type')=='subjective';ok=correct(q,a) if not manual else None
  pts=q.get('points',10) if ok else 0;score+=pts;pending|=manual
  results.append({'question':q,'answer':str(a)[:500],'correct':ok,'points':pts})
  if ok is False:c.execute('INSERT INTO wrongs(student_id,question,source) VALUES(?,?,?)',(at['student_id'],dumps(q),at['source']))
 accuracy=round(sum(x['correct'] is True for x in results)/max(1,len(qs))*100,1)
 c.execute('UPDATE attempts SET answers=?,results=?,status=?,finished=?,score=?,accuracy=? WHERE id=?',(dumps(answers),dumps(results),'pending' if pending else 'submitted',time.time(),score,accuracy,at['id']))
 if not pending:credit(c,at['student_id'],sum(x['correct'] is True for x in results)*2+2,'完成'+at['source'],'attempt:'+str(at['id']))
 log(c,at['student_id'],'提交答卷 '+str(at['id']))

def sweep_attempts(c,uid):
 for a in rows(c,"SELECT * FROM attempts WHERE student_id=? AND status='doing' AND deadline<?",(uid,time.time())):mark(c,a,json.loads(a['answers']),True)

def room_end(c,r,reason='',winner=None):
 if r['settled']:return
 ps=rows(c,'SELECT * FROM players WHERE room_id=?',(r['id'],))
 if winner is None and not reason and len(ps)==2:
  key=lambda p:(p['correct'],-((p['finished'] or r['expires'])-r['starts']))
  winner=None if key(ps[0])==key(ps[1]) else max(ps,key=key)['user_id']
 c.execute("UPDATE rooms SET status='finished',settled=1,winner_id=?,reason=? WHERE id=? AND settled=0",(winner,reason,r['id']))
 for p in ps:credit(c,p['user_id'],3 if reason else (15 if winner==p['user_id'] else 5),'PK结算'+('（异常结束）' if reason else ''),'pk:'+str(r['id']))

def room_tick(c,r):
 now=time.time()
 if r['status'] in ('waiting','ready') and now>r['expires']:c.execute("UPDATE rooms SET status='closed',reason='房间或匹配已超时' WHERE id=?",(r['id'],))
 if r['status']=='playing':
  ps=rows(c,'SELECT * FROM players WHERE room_id=?',(r['id'],))
  disconnected=[p for p in ps if now-p['heartbeat']>35 and not p['finished']]
  if disconnected:room_end(c,r,'玩家掉线，对局终止')
  elif now>=r['expires'] or all(p['finished'] for p in ps):room_end(c,r)
 return one(c,'SELECT * FROM rooms WHERE id=?',(r['id'],))

def room_view(c,u,rid):
 r=one(c,'SELECT * FROM rooms WHERE id=?',(rid,));need(r and u['id'] in (r['host_id'],r['guest_id']),'无房间权限')
 c.execute('UPDATE players SET heartbeat=? WHERE room_id=? AND user_id=?',(time.time(),rid,u['id']))
 r=room_tick(c,r);qs=json.loads(r['questions']);ps=rows(c,'SELECT p.*,u.name FROM players p JOIN users u ON p.user_id=u.id WHERE room_id=?',(rid,))
 r['rule']=json.loads(r['rule']);r['questions']=safe_questions(qs) if r['status']=='playing' and time.time()>=r['starts'] else []
 r['players']=[dict({k:v for k,v in p.items() if k!='answers'},answered=len(json.loads(p['answers']))) for p in ps]
 r['my_answers']=json.loads(next((p['answers'] for p in ps if p['user_id']==u['id']),'{}'))
 if r['status']=='finished':r['review']=[{'question':q,'answer':r['my_answers'].get(str(q['id']),''),'correct':correct(q,r['my_answers'].get(str(q['id']),''))} for q in qs]
 r['server_time']=time.time();return r

def dispatch(c,u,path,d,method):
 uid=u['id']
 if path=='/api/state':
  sweep_attempts(c,uid)
  out={'user':public(one(c,'SELECT * FROM users WHERE id=?',(uid,))),'dicts':rows(c,'SELECT * FROM dictionaries'),'badges':rows(c,'SELECT name FROM badges WHERE user_id=?',(uid,))}
  if u['role']=='teacher':
   out['classes']=rows(c,'SELECT * FROM classes WHERE teacher_id=?',(uid,))
   out['students']=rows(c,'SELECT u.id,u.name,u.phone,m.class_id FROM users u JOIN members m ON u.id=m.student_id JOIN classes cl ON cl.id=m.class_id WHERE cl.teacher_id=?',(uid,))
   out['bindings']=rows(c,"SELECT DISTINCT b.*,p.name parent_name,s.name student_name FROM bindings b JOIN users p ON b.parent_id=p.id JOIN users s ON b.student_id=s.id JOIN members m ON m.student_id=s.id JOIN classes cl ON m.class_id=cl.id WHERE cl.teacher_id=?",(uid,))
   out['questions']=rows(c,'SELECT * FROM questions WHERE teacher_id=? AND deleted=0',(uid,))
   out['papers']=rows(c,'SELECT * FROM papers WHERE teacher_id=?',(uid,))
   out['assignments']=rows(c,'SELECT a.*,p.name,cl.name class_name,(SELECT COUNT(*) FROM attempts t WHERE t.assignment_id=a.id AND t.status<>\'doing\') submitted FROM assignments a JOIN papers p ON p.id=a.paper_id JOIN classes cl ON cl.id=a.class_id WHERE cl.teacher_id=?',(uid,))
   out['attempts']=rows(c,"SELECT t.*,s.name student_name FROM attempts t JOIN users s ON t.student_id=s.id WHERE t.student_id IN (SELECT m.student_id FROM members m JOIN classes cl ON m.class_id=cl.id WHERE cl.teacher_id=?) ORDER BY t.id DESC LIMIT 300",(uid,))
  elif u['role']=='student':
   days={r['day'] for r in rows(c,'SELECT day FROM checkins WHERE user_id=?',(uid,))};today=datetime.now(TZ).date();cursor=today if today.isoformat() in days else today-timedelta(days=1);streak=0
   while cursor.isoformat() in days:streak+=1;cursor-=timedelta(days=1)
   out['streak']=streak;out['checked_today']=today.isoformat() in days
   out['classes']=rows(c,'SELECT cl.* FROM classes cl JOIN members m ON cl.id=m.class_id WHERE m.student_id=?',(uid,))
   out['assignments']=[a for a in rows(c,'SELECT a.*,p.name,p.minutes,t.status attempt_status,t.id attempt_id FROM assignments a JOIN papers p ON a.paper_id=p.id LEFT JOIN attempts t ON t.assignment_id=a.id AND t.student_id=? WHERE a.class_id IN (SELECT class_id FROM members WHERE student_id=?) ORDER BY a.id DESC',(uid,uid)) if not json.loads(a['targets']) or uid in json.loads(a['targets'])]
  elif u['role']=='parent':
   out['children']=rows(c,"SELECT b.*,u.name,u.phone FROM bindings b JOIN users u ON b.student_id=u.id WHERE b.parent_id=?",(uid,))
   names=[x['name'] for x in out['children'] if x['status']=='approved'];out['user']['display_name']='、'.join(names)+'的家长' if names else '待绑定家长'
  elif u['role']=='admin':
   out['users']=rows(c,'SELECT id,phone,name,role,approved,locked FROM users');out['logs']=rows(c,'SELECT * FROM logs ORDER BY id DESC LIMIT 200')
  return out
 if path=='/api/password':
  need(verify(str(d.get('old','')),u['password']),'原密码错误');p=text(d.get('password'),128);need(len(p)>=8,'密码至少8位')
  c.execute('UPDATE users SET password=? WHERE id=?',(password(p),uid));c.execute('DELETE FROM sessions WHERE user_id=?',(uid,));return {'message':'密码已修改，请重新登录'}
 if path=='/api/class/create':
  role(u,'teacher');name=text(d.get('name'),80);code=secrets.token_hex(4).upper();c.execute('INSERT INTO classes(name,teacher_id,code) VALUES(?,?,?)',(name,uid,code));return {'message':'班级创建成功，邀请码：'+code}
 if path=='/api/class/join':
  role(u,'student');cl=one(c,'SELECT * FROM classes WHERE code=?',(text(d.get('code'),30).upper(),));need(cl,'邀请码错误')
  c.execute('INSERT OR IGNORE INTO members VALUES(?,?)',(cl['id'],uid));return {}
 if path=='/api/class/remove':
  role(u,'teacher');own_class(c,u,d.get('class_id'));c.execute('DELETE FROM members WHERE class_id=? AND student_id=?',(d['class_id'],d.get('student_id')));return {}
 if path=='/api/bind':
  role(u,'parent');s=one(c,"SELECT * FROM users WHERE binding_code=? AND role='student'",(text(d.get('code'),30).upper(),));need(s,'绑定码错误')
  need(one(c,'SELECT * FROM members WHERE student_id=?',(s['id'],)),'学生需要先加入班级，再申请绑定')
  c.execute("INSERT INTO bindings(parent_id,student_id) VALUES(?,?) ON CONFLICT(parent_id,student_id) DO UPDATE SET status=CASE WHEN status='approved' THEN status ELSE 'pending' END",(uid,s['id']));return {'message':'已提交，等待教师审核'}
 if path=='/api/bind/review':
  role(u,'teacher');b=one(c,'SELECT * FROM bindings WHERE id=?',(d.get('id'),));need(b and visible_student(c,u,b['student_id']),'无审核权限')
  need(d.get('status') in ('approved','rejected'));c.execute('UPDATE bindings SET status=? WHERE id=?',(d['status'],b['id']));return {}
 if path=='/api/question/save':
  role(u,'teacher');typ=d.get('type','fill');need(typ in ('fill','choice','judge','subjective'));opts=d.get('options',[]);need(isinstance(opts,list) and len(opts)<=8)
  vals=(text(d.get('text')),text(d.get('answer')),str(d.get('explanation',''))[:1000],text(d.get('grade','三年级'),40),text(d.get('topic','整数加减'),40),text(d.get('difficulty','简单'),20),typ,dumps(opts),integer(d.get('points',10),1,100))
  if d.get('id'):
   q=one(c,'SELECT * FROM questions WHERE id=?',(d['id'],));need(q and q['teacher_id']==uid,'无权限');c.execute('UPDATE questions SET text=?,answer=?,explanation=?,grade=?,topic=?,difficulty=?,type=?,options=?,points=? WHERE id=?',vals+(q['id'],))
  else:c.execute('INSERT INTO questions(teacher_id,text,answer,explanation,grade,topic,difficulty,type,options,points) VALUES(?,?,?,?,?,?,?,?,?,?)',(uid,)+vals)
  log(c,uid,'保存题目');return {}
 if path=='/api/question/delete':
  role(u,'teacher');q=one(c,'SELECT * FROM questions WHERE id=?',(d.get('id'),));need(q and q['teacher_id']==uid,'无权限')
  c.execute('UPDATE questions SET deleted=1 WHERE id=?',(q['id'],));return {'message':'已停用题目，历史试卷保留题目快照'}
 if path=='/api/paper/create':
  role(u,'teacher');name=text(d.get('name'),80);ids=d.get('ids',[])
  if d.get('random'):
   pool=rows(c,'SELECT id FROM questions WHERE teacher_id=? AND deleted=0 AND topic=? AND difficulty=?',(uid,d.get('topic'),d.get('difficulty')));n=integer(d.get('count',10),1,100);need(len(pool)>=n,f'符合条件的题目不足，目前只有{len(pool)}题');ids=[x['id'] for x in random.sample(pool,n)]
  need(isinstance(ids,list) and 1<=len(ids)<=100,'请至少选择一道题');qs=question_payload(c,ids);need(all(q['teacher_id']==uid for q in qs),'无题目权限')
  c.execute('INSERT INTO papers(teacher_id,name,questions,minutes,redo) VALUES(?,?,?,?,?)',(uid,name,dumps(qs),integer(d.get('minutes',20),1,180),int(bool(d.get('redo')))));return {}
 if path=='/api/assignment/publish':
  role(u,'teacher');own_class(c,u,d.get('class_id'));p=one(c,'SELECT * FROM papers WHERE id=?',(d.get('paper_id'),));need(p and p['teacher_id']==uid,'无试卷权限')
  deadline=float(d.get('deadline',0));need(time.time()<deadline<time.time()+366*86400,'截止时间不正确');targets=d.get('targets',[]);need(isinstance(targets,list))
  for sid in targets:need(one(c,'SELECT * FROM members WHERE class_id=? AND student_id=?',(d['class_id'],sid)),'指定学生不在班级')
  c.execute('INSERT INTO assignments(paper_id,class_id,targets,deadline) VALUES(?,?,?,?)',(p['id'],d['class_id'],dumps(targets),deadline));log(c,uid,'发布作业');return {}
 if path=='/api/assignment/withdraw':
  role(u,'teacher');a=one(c,'SELECT * FROM assignments WHERE id=?',(d.get('id'),));need(a,'作业不存在');own_class(c,u,a['class_id'])
  targets=json.loads(a['targets']) or [x['student_id'] for x in rows(c,'SELECT student_id FROM members WHERE class_id=?',(a['class_id'],))]
  done=one(c,"SELECT COUNT(*) n FROM attempts WHERE assignment_id=? AND status<>'doing'",(a['id'],))['n'];need(done<len(targets),'全部学生已提交，不可撤回')
  c.execute('UPDATE assignments SET withdrawn=1 WHERE id=?',(a['id'],));return {}
 if path=='/api/attempt/start':
  role(u,'student');aid=d.get('assignment_id');now=time.time();source='专项练习';qs=[]
  if aid:
   a=assignment_access(c,u,aid);old=one(c,'SELECT * FROM attempts WHERE student_id=? AND assignment_id=?',(uid,aid))
   if old:
    if d.get('redo'):
     need(a['redo'] and old['status']=='submitted' and now<a['deadline'],'此作业不允许重做');qs=json.loads(a['questions']);aid=None;deadline=min(a['deadline'],now+a['minutes']*60);source='作业重做'
    else:return {'id':old['id']}
   else:need(now<a['deadline'],'作业已截止');qs=json.loads(a['questions']);deadline=min(a['deadline'],now+a['minutes']*60);source='作业'
  elif d.get('wrong_ids'):
   ws=rows(c,'SELECT * FROM wrongs WHERE student_id=? AND mastered=0',(uid,));ids=d['wrong_ids'];qs=[json.loads(w['question']) for w in ws if w['id'] in ids];need(qs,'没有选择错题');qs=[dict(q,id=i+1) for i,q in enumerate(qs)];deadline=now+1800;source='错题重做'
  else:
   r=rule(d);game=d.get('game');need(game in (None,'24点','比大小','找规律','单位换算'));qs=generate(r,game);deadline=now+r['minutes']*60;source=game or '单人口算'
  cur=c.execute('INSERT INTO attempts(student_id,assignment_id,source,questions,started,deadline) VALUES(?,?,?,?,?,?)',(uid,aid,source,dumps(qs),now,deadline));return {'id':cur.lastrowid}
 if path=='/api/attempt/check':
  role(u,'student');a=one(c,'SELECT * FROM attempts WHERE id=?',(d.get('id'),));need(a and a['student_id']==uid,'无答卷权限')
  need(a['status']=='doing','练习已经结束')
  if a['assignment_id']:assignment_access(c,u,a['assignment_id'])
  if time.time()>=a['deadline']:
   mark(c,a,json.loads(a['answers']),True);return {'ended':True}
  qs=json.loads(a['questions']);qid=str(d.get('question_id'));q=next((q for q in qs if str(q['id'])==qid),None);need(q,'题目不存在')
  old=one(c,'SELECT * FROM question_checks WHERE attempt_id=? AND question_id=?',(a['id'],qid))
  if old:
   ans=old['answer'];ok=None if old['correct'] is None else bool(old['correct'])
  else:
   checked={x['question_id'] for x in rows(c,'SELECT question_id FROM question_checks WHERE attempt_id=?',(a['id'],))}
   expected=next((q for q in qs if str(q['id']) not in checked),None);need(expected and str(expected['id'])==qid,'请按顺序完成题目')
   ans=text(str(d.get('answer','')),500);ok=None if q.get('type')=='subjective' else correct(q,ans)
   c.execute('INSERT INTO question_checks(attempt_id,question_id,answer,correct) VALUES(?,?,?,?)',(a['id'],qid,ans,ok))
   answers=json.loads(a['answers']);answers[qid]=ans;c.execute('UPDATE attempts SET answers=? WHERE id=?',(dumps(answers),a['id']))
  return {'question_id':qid,'answer':ans,'correct':ok,'standard_answer':q['answer'] if ok is not None else None,'explanation':q.get('explanation','') if ok is not None else '', 'ended':False}
 if path in ('/api/attempt/get','/api/attempt/save','/api/attempt/submit'):
  a=one(c,'SELECT * FROM attempts WHERE id=?',(d.get('id'),));need(a and visible_student(c,u,a['student_id']),'无答卷权限')
  if path!='/api/attempt/get':
   need(a['student_id']==uid and a['status']=='doing','无法修改答卷')
   if a['assignment_id']:assignment_access(c,u,a['assignment_id'])
   ans=d.get('answers',{});need(isinstance(ans,dict) and len(dumps(ans))<50000)
   for checked in rows(c,'SELECT question_id,answer FROM question_checks WHERE attempt_id=?',(a['id'],)):ans[checked['question_id']]=checked['answer']
   if time.time()>=a['deadline']:mark(c,a,json.loads(a['answers']),True)
   elif path.endswith('submit'):mark(c,a,ans)
   else:c.execute('UPDATE attempts SET answers=? WHERE id=?',(dumps(ans),a['id']))
   a=one(c,'SELECT * FROM attempts WHERE id=?',(a['id'],))
  elif a['status']=='doing' and time.time()>=a['deadline']:
   mark(c,a,json.loads(a['answers']),True);a=one(c,'SELECT * FROM attempts WHERE id=?',(a['id'],))
  a['questions']=safe_questions(json.loads(a['questions'])) if a['status']=='doing' else json.loads(a['questions']);a['answers']=json.loads(a['answers']);a['results']=json.loads(a['results']);a['server_time']=time.time();a['checks']=[]
  raw_questions={str(q['id']):q for q in json.loads(one(c,'SELECT questions FROM attempts WHERE id=?',(a['id'],))['questions'])}
  for x in rows(c,'SELECT question_id,answer,correct FROM question_checks WHERE attempt_id=?',(a['id'],)):
   q=raw_questions[x['question_id']];a['checks'].append(dict(x,correct=None if x['correct'] is None else bool(x['correct']),standard_answer=q['answer'] if x['correct'] is not None else None,explanation=q.get('explanation','') if x['correct'] is not None else ''))
  return a
 if path=='/api/attempt/grade':
  role(u,'teacher');a=one(c,'SELECT * FROM attempts WHERE id=?',(d.get('id'),));need(a and a['status']=='pending' and visible_student(c,u,a['student_id']),'无批改权限或已批改');rs=json.loads(a['results']);scores=d.get('scores',{})
  for i,r in enumerate(rs):
   if r['correct'] is None:
    pts=integer(scores.get(str(i),0),0,r['question'].get('points',10));r['points']=pts;r['correct']=pts==r['question'].get('points',10)
    if not r['correct']:c.execute('INSERT INTO wrongs(student_id,question,source) VALUES(?,?,?)',(a['student_id'],dumps(r['question']),a['source']))
  c.execute("UPDATE attempts SET results=?,score=?,accuracy=?,comment=?,status='submitted' WHERE id=?",(dumps(rs),sum(r['points'] for r in rs),round(sum(r['correct'] for r in rs)/len(rs)*100,1),str(d.get('comment',''))[:1000],a['id']))
  credit(c,a['student_id'],2+2*sum(r['correct'] for r in rs),'完成作业','attempt:'+str(a['id']));return {}
 if path=='/api/report':
  sid=integer(d.get('student_id',uid),1,100000000);need(visible_student(c,u,sid),'无权查看该学生');s=one(c,'SELECT id,name,balance,earned FROM users WHERE id=?',(sid,));need(s,'学生不存在');sweep_attempts(c,sid)
  ats=rows(c,'SELECT id,source,assignment_id,status,score,accuracy,started,finished,results FROM attempts WHERE student_id=? ORDER BY id DESC',(sid,));wr=rows(c,'SELECT * FROM wrongs WHERE student_id=? ORDER BY id DESC',(sid,));topics={}
  for w in wr:
   w['question']=json.loads(w['question']);t=w['question'].get('topic','其他');topics[t]=topics.get(t,0)+int(not w['mastered'])
  for a in ats:a.pop('results',None)
  return {'student':s,'attempts':ats,'wrongs':wr,'topics':topics,'ledger':rows(c,'SELECT * FROM ledger WHERE user_id=? ORDER BY id DESC LIMIT 300',(sid,)),'badges':rows(c,'SELECT name FROM badges WHERE user_id=?',(sid,)),'pk':rows(c,'SELECT r.id,r.code,r.status,r.winner_id,r.reason,r.starts,p.correct,p.finished FROM rooms r JOIN players p ON r.id=p.room_id WHERE p.user_id=? ORDER BY r.id DESC',(sid,))}
 if path=='/api/wrong/master':
  role(u,'student');c.execute('UPDATE wrongs SET mastered=? WHERE id=? AND student_id=?',(int(bool(d.get('mastered'))),d.get('id'),uid));return {}
 if path=='/api/checkin':
  role(u,'student');day=datetime.now(TZ).strftime('%Y-%m-%d');need(not one(c,'SELECT * FROM checkins WHERE user_id=? AND day=?',(uid,day)),'今天已经签到')
  c.execute('INSERT INTO checkins VALUES(?,?)',(uid,day));credit(c,uid,5,'每日签到','checkin:'+day);return {}
 if path=='/api/ranking':
  cid=d.get('class_id');need(cid,'请选择班级')
  if u['role']=='teacher':own_class(c,u,cid)
  else:need(one(c,'SELECT * FROM members WHERE class_id=? AND student_id=?',(cid,uid)),'无班级权限')
  return rows(c,'SELECT u.name,u.earned,u.id FROM users u JOIN members m ON u.id=m.student_id WHERE m.class_id=? ORDER BY u.earned DESC,u.id',(cid,))
 if path=='/api/wishes':
  if u['role']=='student':return rows(c,'SELECT * FROM wishes WHERE student_id=? ORDER BY id DESC',(uid,))
  role(u,'parent');return rows(c,"SELECT w.*,u.name student_name FROM wishes w JOIN users u ON w.student_id=u.id WHERE w.student_id IN (SELECT student_id FROM bindings WHERE parent_id=? AND status='approved') ORDER BY w.id DESC",(uid,))
 if path=='/api/wish/create':
  role(u,'student');c.execute('INSERT INTO wishes(student_id,name,description) VALUES(?,?,?)',(uid,text(d.get('name'),100),text(d.get('description'),1000)));return {}
 if path=='/api/wish/action':
  w=one(c,'SELECT * FROM wishes WHERE id=?',(d.get('id'),));need(w,'心愿不存在');action=d.get('action')
  if action in ('approve','reject'):
   role(u,'parent');need(visible_student(c,u,w['student_id']) and w['status']=='pending','无权审核或状态已变化');cost=integer(d.get('cost',10),1,100000) if action=='approve' else None
   c.execute('UPDATE wishes SET status=?,cost=?,reviewer_id=?,opinion=? WHERE id=?',('approved' if action=='approve' else 'rejected',cost,uid,str(d.get('opinion',''))[:500],w['id']))
  elif action=='redeem':
   role(u,'student');need(w['student_id']==uid and w['status']=='approved','无法兑换');credit(c,uid,-w['cost'],'兑换心愿：'+w['name'],'redeem:'+str(w['id']));c.execute("UPDATE wishes SET status='redeeming' WHERE id=?",(w['id'],))
  elif action=='fulfill':
   role(u,'parent');need(visible_student(c,u,w['student_id']) and w['reviewer_id']==uid and w['status']=='redeeming','仅承诺奖励的家长可兑现');c.execute("UPDATE wishes SET status='fulfilled' WHERE id=?",(w['id'],))
  elif action=='cancel':
   need(w['status']=='redeeming' and ((u['role']=='student' and uid==w['student_id']) or (u['role']=='parent' and uid==w['reviewer_id'])),'无法取消')
   credit(c,w['student_id'],w['cost'],'取消兑换退款','refund:'+str(w['id']));c.execute("UPDATE wishes SET status='cancelled' WHERE id=?",(w['id'],))
  else:raise Error('操作不存在')
  log(c,uid,'心愿操作 '+str(w['id'])+' '+action);return {}
 if path in ('/api/room/create','/api/room/match','/api/room/join'):
  role(u,'student');now=time.time()
  for old in rows(c,"SELECT * FROM rooms WHERE status IN ('waiting','ready','playing') AND (host_id=? OR guest_id=?)",(uid,uid)):
   old=room_tick(c,old)
   if old['status'] in ('waiting','ready','playing'):return {'id':old['id']}
  if path.endswith('join'):
   r=one(c,"SELECT * FROM rooms WHERE code=? AND mode='room'",(text(d.get('code'),20).upper(),));need(r,'房间码不存在');r=room_tick(c,r);need(r['status']=='waiting' and not r['guest_id'] and r['host_id']!=uid,'房间已满或已关闭')
  else:
   ru=rule(d);r=None;mode='match' if path.endswith('match') else 'room'
   if mode=='match':
    for candidate in rows(c,"SELECT * FROM rooms WHERE mode='match' AND status='waiting' AND guest_id IS NULL AND host_id<>? ORDER BY id",(uid,)):
     candidate=room_tick(c,candidate)
     if candidate['status']=='waiting' and candidate['rule']==dumps(ru):r=candidate;break
   if not r:
    code=secrets.token_hex(3).upper();cur=c.execute('INSERT INTO rooms(code,mode,rule,host_id,expires) VALUES(?,?,?,?,?)',(code,mode,dumps(ru),uid,now+(120 if mode=='match' else 600)));rid=cur.lastrowid
    c.execute('INSERT INTO players(room_id,user_id,heartbeat) VALUES(?,?,?)',(rid,uid,now));return {'id':rid}
  c.execute("UPDATE rooms SET guest_id=?,status='ready',expires=? WHERE id=?",(uid,now+120,r['id']));c.execute('INSERT INTO players(room_id,user_id,heartbeat) VALUES(?,?,?)',(r['id'],uid,now));return {'id':r['id']}
 if path=='/api/room/get':return room_view(c,u,d.get('id'))
 if path in ('/api/room/ready','/api/room/answer','/api/room/leave'):
  role(u,'student');r=one(c,'SELECT * FROM rooms WHERE id=?',(d.get('id'),));need(r and uid in (r['host_id'],r['guest_id']),'无房间权限');r=room_tick(c,r);now=time.time()
  if path.endswith('leave'):
   if r['status']=='playing':room_end(c,r,'玩家中途退出，对局终止')
   elif r['status'] in ('waiting','ready'):c.execute("UPDATE rooms SET status='closed',reason='玩家已离开，请重新匹配或创建房间' WHERE id=?",(r['id'],))
  elif path.endswith('ready'):
   need(r['status']=='ready','请等待另一名同学加入');field='host_ready' if uid==r['host_id'] else 'guest_ready';c.execute('UPDATE rooms SET '+field+'=1 WHERE id=?',(r['id'],));r=one(c,'SELECT * FROM rooms WHERE id=?',(r['id'],))
   if r['host_ready'] and r['guest_ready']:
    ru=json.loads(r['rule']);c.execute("UPDATE rooms SET status='playing',questions=?,starts=?,expires=? WHERE id=?",(dumps(generate(ru)),now+3,now+3+ru['minutes']*60,r['id']));c.execute('UPDATE players SET heartbeat=? WHERE room_id=?',(now,r['id']))
  else:
   need(r['status']=='playing' and now>=r['starts'] and now<r['expires'],'当前不可答题');p=one(c,'SELECT * FROM players WHERE room_id=? AND user_id=?',(r['id'],uid));need(not p['finished'],'已完成答题');qs=json.loads(r['questions']);qid=str(d.get('question_id'));ans=json.loads(p['answers']);need(qid not in ans,'此题已提交');q=next((q for q in qs if str(q['id'])==qid),None);need(q,'题目不存在');answer=str(d.get('answer',''))[:500];ans[qid]=answer;ok=correct(q,answer)
   if not ok:c.execute('INSERT INTO wrongs(student_id,question,source) VALUES(?,?,?)',(uid,dumps(q),'口算PK'))
   finished=now if len(ans)==len(qs) else None;c.execute('UPDATE players SET answers=?,correct=correct+?,finished=?,heartbeat=? WHERE room_id=? AND user_id=?',(dumps(ans),int(ok),finished,now,r['id'],uid));r=room_tick(c,r)
  view=room_view(c,u,r['id'])
  if path.endswith('answer'):view['last_feedback']={'correct':ok,'answer':answer,'standard_answer':q['answer'],'explanation':q.get('explanation','')}
  return view
 if path=='/api/admin/user':
  role(u,'admin');target=one(c,'SELECT * FROM users WHERE id=?',(d.get('id'),));need(target and target['role']!='admin','不能修改管理员')
  if d.get('action')=='approve':need(target['role']=='teacher');c.execute('UPDATE users SET approved=1 WHERE id=?',(target['id'],))
  elif d.get('action')=='lock':c.execute('UPDATE users SET locked=? WHERE id=?',(int(bool(d.get('locked'))),target['id']));c.execute('DELETE FROM sessions WHERE user_id=?',(target['id'],))
  log(c,uid,'管理用户 '+str(target['id']));return {}
 if path=='/api/reset-password':
  role(u,'admin','teacher');target=one(c,'SELECT * FROM users WHERE id=?',(d.get('id'),));need(target and target['role']!='admin','无法重置')
  if u['role']=='teacher':need(target['role']=='student' and visible_student(c,u,target['id']),'只能重置本班学生密码')
  p=text(d.get('password'),128);need(len(p)>=8,'密码至少8位');c.execute('UPDATE users SET password=? WHERE id=?',(password(p),target['id']));c.execute('DELETE FROM sessions WHERE user_id=?',(target['id'],));log(c,uid,'重置密码 '+str(target['id']));return {}
 if path=='/api/dictionary':
  role(u,'admin')
  if d.get('delete'):c.execute('DELETE FROM dictionaries WHERE id=?',(d['delete'],))
  else:c.execute('INSERT INTO dictionaries(kind,value) VALUES(?,?)',(text(d.get('kind'),30),text(d.get('value'),50)))
  return {}
 raise Error('接口不存在',404)

def xlsx(data):
 """生成无依赖的标准 XLSX，文本使用 inlineStr 避免公式注入。"""
 def col(n):
  s=''
  while n:n,r=divmod(n-1,26);s=chr(65+r)+s
  return s
 body=[]
 for i,row in enumerate(data,1):
  cells=[]
  for j,v in enumerate(row,1):cells.append(f'<c r="{col(j)}{i}" t="inlineStr"><is><t>{html.escape(str(v))}</t></is></c>')
  body.append(f'<row r="{i}">'+''.join(cells)+'</row>')
 files={'[Content_Types].xml':'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>','_rels/.rels':'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>','xl/workbook.xml':'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="学情报告" sheetId="1" r:id="rId1"/></sheets></workbook>','xl/_rels/workbook.xml.rels':'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>','xl/worksheets/sheet1.xml':'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'+''.join(body)+'</sheetData></worksheet>'}
 out=io.BytesIO()
 with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:
  for k,v in files.items():z.writestr(k,v)
 return out.getvalue()

def app(env,start):
 path=env.get('PATH_INFO','/');method=env['REQUEST_METHOD'];headers=[('Content-Type','application/json; charset=utf-8'),('Cache-Control','no-store'),('X-Content-Type-Options','nosniff'),('X-Frame-Options','DENY'),('Referrer-Policy','same-origin')]
 status=200
 try:
  if not path.startswith('/api/'):
   need(method=='GET','不支持的请求');file=BASE/'static'/('index.html' if path=='/' else path.lstrip('/'))
   need(file.resolve().is_relative_to((BASE/'static').resolve()) and file.is_file(),'页面不存在')
   typ={'.html':'text/html; charset=utf-8','.js':'application/javascript; charset=utf-8','.css':'text/css; charset=utf-8'}.get(file.suffix,'application/octet-stream');start('200 OK',[('Content-Type',typ),('X-Content-Type-Options','nosniff')]);return [file.read_bytes()]
  from urllib.parse import parse_qs
  if method=='POST':
   length=int(env.get('CONTENT_LENGTH') or 0);need(0<=length<=200000,'请求过大');origin=env.get('HTTP_ORIGIN')
   need(not origin or origin.split('://',1)[-1]==env.get('HTTP_HOST'),'请求来源不合法')
   need('application/json' in env.get('CONTENT_TYPE',''),'必须使用JSON请求');d=json.loads(env['wsgi.input'].read(length) or b'{}');need(isinstance(d,dict))
  else:d={k:v[-1] for k,v in parse_qs(env.get('QUERY_STRING','')).items()}
  with db() as c:
   c.execute('BEGIN IMMEDIATE')
   if path=='/api/register':
    need(method=='POST');phone=str(d.get('phone',''));need(re.fullmatch(r'1[3-9]\d{9}',phone),'请输入11位大陆手机号');p=text(d.get('password'),128);need(len(p)>=8,'密码至少8位');r=d.get('role');need(r in ('student','teacher','parent'),'身份不正确');name=text(d.get('name'),40)
    need(not one(c,'SELECT id FROM users WHERE phone=?',(phone,)),'此手机号已注册')
    c.execute('INSERT INTO users(phone,password,name,role,approved,binding_code) VALUES(?,?,?,?,?,?)',(phone,password(p),name,r,1,secrets.token_hex(5).upper() if r=='student' else None));out={'message':'注册成功，请使用手机号和密码登录'}
   elif path=='/api/login':
    need(method=='POST');u=one(c,'SELECT * FROM users WHERE phone=?',(str(d.get('phone','')),));need(u and verify(str(d.get('password','')),u['password']),'手机号或密码错误');need(u['approved'] and not u['locked'],'账号不可用或已锁定');token=secrets.token_urlsafe(32);c.execute('DELETE FROM sessions WHERE expires<?',(time.time(),));c.execute('INSERT INTO sessions VALUES(?,?,?)',(token,u['id'],time.time()+86400*7));headers.append(('Set-Cookie','session='+token+'; HttpOnly; SameSite=Strict; Path=/; Max-Age=604800'+('; Secure' if env.get('wsgi.url_scheme')=='https' else '')));log(c,u['id'],'登录');out={'user':public(u)}
   else:
    cookies=SimpleCookie();cookies.load(env.get('HTTP_COOKIE',''));token=cookies['session'].value if 'session' in cookies else '';u=one(c,'SELECT u.* FROM sessions s JOIN users u ON s.user_id=u.id WHERE s.token=? AND s.expires>? AND u.locked=0 AND u.approved=1',(token,time.time()));
    if not u:raise Error('请先登录',401)
    readonly=('/api/state','/api/report','/api/wishes','/api/ranking','/api/attempt/get','/api/room/get','/api/export','/api/backup','/api/paper/print')
    need(method=='POST' or path in readonly,'请使用POST请求')
    if path=='/api/logout':c.execute('DELETE FROM sessions WHERE token=?',(token,));headers.append(('Set-Cookie','session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0'));out={}
    elif path=='/api/backup':
     role(u,'admin');outdb=sqlite3.connect(':memory:'); # 使用独立只读连接进行在线备份，避免写事务自锁
     c.commit()
     with db() as source:source.backup(outdb)
     data=outdb.serialize();outdb.close();start('200 OK',[('Content-Type','application/octet-stream'),('Content-Disposition','attachment; filename="math-backup.db"'),('Cache-Control','no-store')]);return [data]
    elif path=='/api/export':
     role(u,'teacher');ats=rows(c,"SELECT s.name,s.phone,t.source,t.score,t.accuracy,t.status,t.started FROM attempts t JOIN users s ON t.student_id=s.id WHERE t.student_id IN (SELECT m.student_id FROM members m JOIN classes cl ON cl.id=m.class_id WHERE cl.teacher_id=?) ORDER BY t.id DESC",(u['id'],));need(ats,'暂无数据可导出');data=xlsx([['姓名','手机号','来源','得分','正确率','状态','开始时间']]+[[a['name'],a['phone'],a['source'],a['score'],a['accuracy'],a['status'],datetime.fromtimestamp(a['started'],TZ).isoformat()] for a in ats]);start('200 OK',[('Content-Type','application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),('Content-Disposition','attachment; filename="learning-report.xlsx"')]);return [data]
    elif path=='/api/paper/print':
     role(u,'teacher');p=one(c,'SELECT * FROM papers WHERE id=?',(d.get('id'),));need(p and p['teacher_id']==u['id'],'无试卷权限');show=d.get('answers')=='1';body=''.join('<section><p>'+str(i+1)+'. '+html.escape(q['text'])+'（'+str(q['points'])+'分）</p>'+('答案：'+html.escape(q['answer'])+'<p>'+html.escape(q.get('explanation',''))+'</p>' if show else '<br><br>')+'</section>' for i,q in enumerate(json.loads(p['questions'])));data=('<!doctype html><meta charset="utf-8"><title>'+html.escape(p['name'])+'</title><style>body{font:18px sans-serif;margin:40px}section{break-inside:avoid;border-bottom:1px dashed #aaa;padding:12px}@media print{button{display:none}}</style><button onclick="window.print()">打印 / 另存为PDF</button><h1>'+html.escape(p['name'])+'</h1><p>姓名：________ 班级：________　限时：'+str(p['minutes'])+'分钟</p>'+body).encode();start('200 OK',[('Content-Type','text/html; charset=utf-8')]);return [data]
    else:out=dispatch(c,u,path,d,method)
  payload=dumps({'ok':True,'data':out}).encode()
 except Error as e:status=e.status;payload=dumps({'ok':False,'error':e.msg}).encode()
 except sqlite3.IntegrityError:status=400;payload=dumps({'ok':False,'error':'数据重复或关联数据不存在，请检查输入'}).encode()
 except (ValueError,TypeError,KeyError,OverflowError):status=400;payload=dumps({'ok':False,'error':'输入格式不正确，请检查填写内容'}).encode()
 except Exception:
  import traceback;traceback.print_exc();status=500;payload=dumps({'ok':False,'error':'服务器处理失败，请查看终端日志'}).encode()
 start(str(status)+' '+{200:'OK',400:'Bad Request',401:'Unauthorized',404:'Not Found',500:'Internal Server Error'}.get(status,'Error'),headers);return [payload]
def maintenance():
 """到期自动交卷及PK超时结算，不依赖学生再次打开页面。"""
 while True:
  time.sleep(3)
  try:
   with db() as c:
    c.execute('BEGIN IMMEDIATE')
    for a in rows(c,"SELECT t.* FROM attempts t LEFT JOIN assignments a ON t.assignment_id=a.id WHERE t.status='doing' AND t.deadline<? AND COALESCE(a.withdrawn,0)=0",(time.time(),)):
     mark(c,a,json.loads(a['answers']),True)
    for r in rows(c,"SELECT * FROM rooms WHERE status IN ('waiting','ready','playing')"):room_tick(c,r)
  except Exception:
   import traceback;traceback.print_exc()

class Server(ThreadingMixIn,WSGIServer):daemon_threads=True
if __name__=='__main__':
 init();import threading;threading.Thread(target=maintenance,daemon=True).start();host=os.environ.get('HOST','127.0.0.1');port=int(os.environ.get('PORT','8000'));print(f'数学乐园已启动：http://{host}:{port}',flush=True)
 with make_server(host,port,app,server_class=Server) as s:s.serve_forever()
