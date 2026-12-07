"""分级出题回归：独立解析显示算式，不依赖生成器保存的答案。"""
import ast
import contextlib
import io
import json
import os
import random
import re
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import server as s
import question_generator as g
import test_system


def solve(source):
    source=source.replace('×','*').replace('÷','/').replace('−','-').strip()
    tree=ast.parse(source,mode='eval');values=[];ops=[];literals=[]
    def walk(n):
        if isinstance(n,ast.Constant) and type(n.value) in (int,float):
            v=Fraction(str(n.value));literals.append(v);return v
        if isinstance(n,ast.UnaryOp) and isinstance(n.op,ast.USub):
            return -walk(n.operand)
        if not isinstance(n,ast.BinOp):raise AssertionError('不允许的算式节点')
        a,b=walk(n.left),walk(n.right)
        if isinstance(n.op,ast.Add):v=a+b;ops.append('+')
        elif isinstance(n.op,ast.Sub):v=a-b;ops.append('-')
        elif isinstance(n.op,ast.Mult):v=a*b;ops.append('*')
        elif isinstance(n.op,ast.Div):
            if b==0:raise AssertionError('除数为零')
            v=a/b;ops.append('/')
        else:raise AssertionError('不允许的运算符')
        values.append(v);return v
    return walk(tree.body),values,ops,literals


class DifficultyGenerationTests(unittest.TestCase):
    def setUp(self):random.seed(20261207)
    def test_all_arithmetic_answers_and_step_counts(self):
        for topic in g.TOPICS[:-1]:
            for i,level in enumerate(g.DIFFICULTIES):
                for _ in range(4):
                    questions=s.generate({'topic':topic,'difficulty':level,'count':30})
                    for q in questions:
                        value,values,_,_=solve(q['text'].split('=')[0])
                        self.assertEqual(value,Fraction(q['answer']),q['text'])
                        self.assertEqual(q['operator_count'],i+1)
                        self.assertEqual(len(q['operators']),i+1)
                        if i == 2 and topic in g.PRACTICE_TOPICS:
                            self.assertIn('(-', q['text'])
                        else:
                            self.assertTrue(all(v>=0 for v in values),q['text'])
                        if topic in ('整数','整数加减','表内乘除','四则混合'):
                            self.assertTrue(all(v.denominator==1 for v in values),q['text'])
                        if topic=='小数':
                            self.assertNotIn('/',q['answer'])
                            self.assertTrue(all(10000%v.denominator==0 for v in values))
                        if i==2:self.assertIn('(',q['text'])
    def test_integer_ranges_and_mixed_operator_coverage(self):
        for i,level in enumerate(g.DIFFICULTIES):
            limit=(20,100,1000)[i]
            for q in s.generate({'topic':'整数加减','difficulty':level,'count':30}):
                value,values,_,numbers=solve(q['text'].split('=')[0]);self.assertLessEqual(value,limit);self.assertTrue(all(n<=limit for n in numbers))
            qs=s.generate({'topic':'四则混合','difficulty':level,'count':30})
            self.assertEqual(set(op for q in qs for op in q['operators']),set('+-*/'))
            if i:self.assertTrue(all(len(set(q['operators']))>=2 for q in qs))
    def test_same_denominator_easy_and_different_medium(self):
        for q in s.generate({'topic':'分数','difficulty':'简单','count':30}):
            dens=re.findall(r'/([0-9]+)',q['text']);self.assertEqual(len(set(dens)),1)
        for topic in g.PRACTICE_TOPICS:
            for i, difficulty in enumerate(g.DIFFICULTIES):
                qs = s.generate({'topic': topic, 'difficulty': difficulty, 'count': 30})
                operators = {op for q in qs for op in q['operators']}
                self.assertEqual(operators, set('+-' if i == 0 else '+-*/'))
                if i == 2:
                    self.assertEqual({Fraction(q['answer']) < 0 for q in qs}, {True, False})
                if i == 1:
                    self.assertTrue(all(set(q['operators']) & set('*/') for q in qs))
    def test_comparison_structure_and_correct_sign(self):
        for i,level in enumerate(g.DIFFICULTIES):
            qs=s.generate({'topic':'比大小','difficulty':level,'count':30})
            self.assertEqual({q['answer'] for q in qs},{'>','<','='})
            for q in qs:
                left,right=q['text'].split('（')[0].split('□');lv,_,lo,_=solve(left);rv,_,ro,_=solve(right)
                self.assertEqual(q['answer'],'>' if lv>rv else '<' if lv<rv else '=')
                self.assertEqual(q['operator_count'],(0,4,6)[i]);self.assertEqual(len(lo)+len(ro),(0,4,6)[i])
    def test_24_point_pools_are_solvable_and_separate(self):
        pools=[]
        for level in range(3):
            pool=set()
            for numbers,answer in g._POINT24[level]:
                value,nums=s.evaluate(answer);self.assertEqual(value,24);self.assertEqual(sorted(nums),sorted(numbers));pool.add(tuple(sorted(numbers)))
                if level==0:self.assertNotIn('÷',answer)
                if level==2:self.assertIn('÷',answer)
            pools.append(pool)
        self.assertFalse(pools[0]&pools[1] or pools[1]&pools[2] or pools[0]&pools[2])
    def test_patterns_use_different_rules(self):
        for i,level in enumerate(g.DIFFICULTIES):
            for q in s.generate({'topic':'整数加减','difficulty':level,'count':30},'找规律'):
                seq=list(map(int,re.findall(r'\d+',q['text'])));answer=int(q['answer'])
                if i==0:
                    step=seq[1]-seq[0];self.assertTrue(all(b-a==step for a,b in zip(seq,seq[1:])));self.assertEqual(answer,seq[-1]+step)
                elif i==1:
                    k=seq[1]//seq[0];self.assertTrue(all(b==a*k for a,b in zip(seq,seq[1:])));self.assertEqual(answer,seq[-1]*k)
                elif len(seq)==4:
                    diffs=[b-a for a,b in zip(seq,seq[1:])];self.assertEqual(answer,seq[-1]+2*diffs[-1]-diffs[-2])
                else:
                    diffs=[b-a for a,b in zip(seq,seq[1:])];self.assertEqual(diffs[0],diffs[2]);self.assertEqual(diffs[1],diffs[3]);self.assertEqual(answer,seq[-1]+diffs[0])
    def test_units_have_exact_answers_at_all_levels(self):
        factors={'米':100,'厘米':1,'千克':1000,'克':1,'小时':60,'分钟':1,'元':10,'角':1}
        for level in g.DIFFICULTIES:
            for q in s.generate({'topic':'整数加减','difficulty':level,'count':30},'单位换算'):
                left,target=q['text'].split('=');unit=target.replace('？','').strip();parts=re.split(r'([+−])',left)
                total=Fraction(0);sign=1
                for part in parts:
                    if part=='+':sign=1;continue
                    if part=='−':sign=-1;continue
                    terms=re.findall(r'(\d+)(千克|厘米|分钟|小时|米|克|元|角)',part)
                    total+=sign*sum(int(n)*factors[u] for n,u in terms)
                self.assertEqual(Fraction(q['answer']),total/factors[unit],q['text'])
    def test_repeated_generation_and_payload_hides_answers(self):
        for topic in g.TOPICS:
            qs=s.generate({'topic':topic,'difficulty':'困难','count':30})
            self.assertEqual(len({q['text'] for q in qs}),30)
            for q in s.safe_questions(qs):
                self.assertNotIn('answer',q);self.assertNotIn('explanation',q);self.assertNotIn('solution',q)


class DifficultyIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.old_db=s.DB_PATH;s.DB_PATH=str(Path(self.tmp.name)/'test.db')
        os.environ['ADMIN_PASSWORD']='AdminPass123'
        with contextlib.redirect_stdout(io.StringIO()):s.init()
        self.a=self.student('13800000011');self.b=self.student('13800000012')
    def tearDown(self):s.DB_PATH=self.old_db;self.tmp.cleanup()
    def student(self,phone):
        c=test_system.Client();c.ok('register',{'phone':phone,'name':'测试学生','role':'student','password':'Password123'});c.ok('login',{'phone':phone,'password':'Password123'});return c
    def test_hard_practice_checks_and_records_correct_answers(self):
        a=self.a.ok('attempt/start',{'topic':'整数','difficulty':'困难','count':5});v=self.a.ok('attempt/get',a)
        for q in v['questions']:
            self.assertEqual(q['operator_count'],3);self.assertNotIn('answer',q)
            answer=solve(q['text'].split('=')[0])[0];f=self.a.ok('attempt/check',dict(a,question_id=q['id'],answer=str(answer).replace('-', '−')));self.assertTrue(f['correct'])
        r=self.a.ok('attempt/submit',dict(a,answers={}));self.assertEqual(r['accuracy'],100)
    def test_invalid_difficulty_is_not_silently_accepted(self):
        for d in [{'difficulty':'超级简单'},{'topic':'不支持的题型'}]:
            self.assertFalse(self.a.request('attempt/start',d)['ok']);self.assertFalse(self.a.request('room/create',d)['ok'])
        with s.db() as c:self.assertEqual(s.one(c,'SELECT COUNT(*) n FROM attempts')['n'],0)
    def test_pk_uses_same_hard_questions_and_comparison_feedback(self):
        r=self.a.ok('room/create',{'topic':'比大小','difficulty':'困难','count':3});v=self.a.ok('room/get',r);self.b.ok('room/join',{'code':v['code']});self.a.ok('room/ready',r);self.b.ok('room/ready',r)
        with s.db() as c:c.execute('UPDATE rooms SET starts=? WHERE id=?',(time_value()-1,r['id']))
        av=self.a.ok('room/get',r);bv=self.b.ok('room/get',r);self.assertEqual(av['questions'],bv['questions'])
        for q in av['questions']:
            self.assertEqual(q['operator_count'],6);left,right=q['text'].split('（')[0].split('□');a,b=solve(left)[0],solve(right)[0];answer='>' if a>b else '<' if a<b else '='
            self.assertTrue(self.a.ok('room/answer',dict(r,question_id=q['id'],answer=answer))['last_feedback']['correct'])
            self.b.ok('room/answer',dict(r,question_id=q['id'],answer=answer))
        self.assertEqual(self.a.ok('room/get',r)['status'],'finished')
    def test_matching_keeps_difficulty_distinct(self):
        a=self.a.ok('room/match',{'topic':'四则混合','difficulty':'简单'});b=self.b.ok('room/match',{'topic':'四则混合','difficulty':'困难'});self.assertNotEqual(a['id'],b['id'])
        self.b.ok('room/leave',b);b=self.b.ok('room/match',{'topic':'四则混合','difficulty':'简单'});self.assertEqual(a,b)


def time_value():
    import time
    return time.time()

if __name__=='__main__':unittest.main(verbosity=2)
