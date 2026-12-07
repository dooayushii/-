"""可选演示数据：只新增不存在的演示账号，不覆盖已有用户。"""
import server as s
import time,json

def seed():
 s.init()
 with s.db() as c:
  for phone,name,role in [('13800000001','王老师','teacher'),('13800000002','张小明','student'),('13800000003','李小红','student'),('13800000004','张妈妈','parent')]:
   if not s.one(c,'SELECT id FROM users WHERE phone=?',(phone,)):
    c.execute('INSERT INTO users(phone,password,name,role,approved,binding_code) VALUES(?,?,?,?,1,?)',(phone,s.password('Math123456'),name,role,'DEMO'+phone[-4:] if role=='student' else None))
  teacher=s.one(c,'SELECT id FROM users WHERE phone=?',('13800000001',))['id'];a=s.one(c,'SELECT id FROM users WHERE phone=?',('13800000002',))['id'];b=s.one(c,'SELECT id FROM users WHERE phone=?',('13800000003',))['id'];p=s.one(c,'SELECT id FROM users WHERE phone=?',('13800000004',))['id']
  cl=s.one(c,'SELECT * FROM classes WHERE code=?',('MATH2026',))
  if not cl:
   cur=c.execute('INSERT INTO classes(name,teacher_id,code) VALUES(?,?,?)',('三年级一班',teacher,'MATH2026'));cid=cur.lastrowid
  else:cid=cl['id']
  for uid in (a,b):c.execute('INSERT OR IGNORE INTO members VALUES(?,?)',(cid,uid))
  c.execute("INSERT OR IGNORE INTO bindings(parent_id,student_id,status) VALUES(?,?,'approved')",(p,a))
  if not s.one(c,'SELECT id FROM questions WHERE teacher_id=?',(teacher,)):
   for topic in list(s.TOPICS):
    for difficulty in ['简单','中等','困难']:
     for q in s.generate({'count':15,'topic':topic,'difficulty':difficulty}):
      c.execute('INSERT INTO questions(teacher_id,text,answer,explanation,grade,topic,difficulty,type,points) VALUES(?,?,?,?,?,?,?,?,?)',(teacher,q['text'],q['answer'],q['explanation'],'三年级',topic,difficulty,'fill',10))
   c.execute('INSERT INTO questions(teacher_id,text,answer,explanation,grade,topic,difficulty,type,options,points) VALUES(?,?,?,?,?,?,?,?,?,?)',(teacher,'下面哪个数是偶数？','8','能被2整除的数是偶数','三年级','整数加减','简单','choice',json.dumps(['3','5','8','9']),10))
   c.execute('INSERT INTO questions(teacher_id,text,answer,explanation,grade,topic,difficulty,type,points) VALUES(?,?,?,?,?,?,?,?,?)',(teacher,'12除以3等于4，对吗？','对','3乘4等于12','三年级','表内乘除','简单','judge',10))
   c.execute('INSERT INTO questions(teacher_id,text,answer,explanation,grade,topic,difficulty,type,points) VALUES(?,?,?,?,?,?,?,?,?)',(teacher,'小明有12支笔，平均分给3位同学，请列式并说明。','12÷3=4，每人4支','总数除以人数','三年级','表内乘除','中等','subjective',10))
  if not s.one(c,'SELECT id FROM papers WHERE teacher_id=?',(teacher,)):
   qs=s.rows(c,'SELECT * FROM questions WHERE teacher_id=? ORDER BY id LIMIT 8',(teacher,));cur=c.execute('INSERT INTO papers(teacher_id,name,questions,minutes,redo) VALUES(?,?,?,?,1)',(teacher,'每日数学小练习',s.dumps(qs),20));c.execute('INSERT INTO assignments(paper_id,class_id,deadline) VALUES(?,?,?)',(cur.lastrowid,cid,time.time()+7*86400))
  for uid in (a,b):s.credit(c,uid,100,'初始演示积分','demo:initial')
  if not s.one(c,'SELECT id FROM wishes WHERE student_id=?',(a,)):
   c.execute("INSERT INTO wishes(student_id,name,description,status,cost,reviewer_id,opinion) VALUES(?,?,?,'approved',50,?,?)",(a,'一本喜欢的课外书','完成练习后，想读一本新的童话书。',p,'坚持练习，我们一起去选书！'))
 print('演示账号已准备，密码均为 Math123456（仅适用于新创建的演示账号）')
 for phone,role in [('13800000001','教师'),('13800000002','学生张小明'),('13800000003','学生李小红'),('13800000004','家长')]:print(role,phone)
if __name__=='__main__':seed()
