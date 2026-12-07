"""按数值范围、运算步数、优先级和题目结构分级的出题器。

所有答案由表达式树以 Fraction 精确计算；不执行字符串 eval。
生成器不访问数据库，因此不会修改旧作业、成绩或教师手动录入题目。
"""
import json
import random
from decimal import Decimal
from fractions import Fraction

PRACTICE_TOPICS = ('整数', '小数', '分数')
TOPICS = ('整数', '整数加减', '表内乘除', '四则混合', '小数', '分数', '比大小')
DIFFICULTIES = ('简单', '中等', '困难')
GAMES = ('24点', '比大小', '找规律', '单位换算')
VERSION = 'difficulty-v3'
_SYMBOL = {'+': '+', '-': '−', '*': '×', '/': '÷'}


def _decimal(value):
    value = Fraction(value)
    text = format(Decimal(value.numerator) / Decimal(value.denominator), 'f')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    return text if '.' in text else text + '.0'


def _n(value, mode='integer'):
    value = Fraction(value)
    if mode == 'decimal':
        label = _decimal(value)
    elif value.denominator == 1:
        label = str(value.numerator)
    else:
        label = f'({value.numerator}/{value.denominator})'
    if value < 0 and not label.startswith('('):
        label = f'({label})'
    return ('number', value, label)


def _b(op, left, right):
    return (op, left, right)


def _g(expr):
    return ('group', expr)


def _value(expr):
    op = expr[0]
    if op == 'number':
        return expr[1]
    if op == 'group':
        return _value(expr[1])
    a, b = _value(expr[1]), _value(expr[2])
    if op == '+': return a + b
    if op == '-': return a - b
    if op == '*': return a * b
    if not b: raise ZeroDivisionError
    return a / b


def _ops(expr):
    if expr[0] == 'number': return []
    if expr[0] == 'group': return _ops(expr[1])
    return _ops(expr[1]) + [expr[0]] + _ops(expr[2])


def _values(expr):
    if expr[0] == 'number': return [expr[1]]
    if expr[0] == 'group': return _values(expr[1])
    return _values(expr[1]) + _values(expr[2]) + [_value(expr)]


def _render(expr, parent=0, right_child=False):
    op = expr[0]
    if op == 'number': return expr[2]
    if op == 'group': return '(' + _render(expr[1]) + ')'
    prec = 1 if op in ('+', '-') else 2
    # 同优先级右子树也加括号，保证 a-(b-c)、a÷(b×c) 等不改变意义。
    left = _render(expr[1], prec)
    right = _render(expr[2], prec, True)
    text = f'{left} {_SYMBOL[op]} {right}'
    return '(' + text + ')' if prec < parent or (right_child and prec == parent) else text


def _explanation(expr, mode='fraction'):
    lines = []
    def visit(e):
        if e[0] == 'number': return
        if e[0] == 'group': visit(e[1]); return
        visit(e[1]); visit(e[2])
        v = _value(e)
        answer = _decimal(v) if mode == 'decimal' else str(v)
        lines.append(f'{_render(e)} = {answer}')
    visit(expr)
    return '先算括号，再算乘除，最后算加减。' + '；'.join(dict.fromkeys(lines))


def _bounded(builder, bound, integer=False, finite_decimal=False, max_denominator=None):
    for _ in range(500):
        e = builder()
        try: vals = _values(e)
        except ZeroDivisionError: continue
        if not all(0 <= v <= bound for v in vals): continue
        if integer and any(v.denominator != 1 for v in vals): continue
        if finite_decimal and any(10000 % v.denominator for v in vals): continue
        if max_denominator and any(v.denominator > max_denominator for v in vals): continue
        return e
    raise ValueError('无法在指定范围内生成合法题目')


def _add_sub(level, family):
    limit = (20, 100, 1000)[level]
    def build():
        nums = [_n(random.randint(1, limit)) for _ in range(level + 2)]
        if level == 0:
            a, b = sorted(nums, key=_value, reverse=True)
            return _b('+' if family % 2 == 0 else '-', a, b)
        if level == 1:
            return _b('-', _b('+', nums[0], nums[1]), nums[2]) if family % 2 == 0 else _b('+', _b('-', nums[0], nums[1]), nums[2])
        # 困难的加减专项仍保持加减题型，新增三步和括号，不暗中改成乘除。
        return _b('-', _g(_b('+', nums[0], nums[1])), _g(_b('-', nums[2], nums[3]))) if family % 2 == 0 else _b('+', _g(_b('-', nums[0], nums[1])), _g(_b('-', nums[2], nums[3])))
    return _bounded(build, limit, integer=True)


def _mul_div(level, family):
    a, b = random.randint(2, 9), random.randint(2, 9)
    if level == 0:
        return _b('*', _n(a), _n(b)) if family % 2 == 0 else _b('/', _n(a*b), _n(b))
    def build():
        a, b, c, d = [random.randint(2, 9) for _ in range(4)]
        if level == 1:
            if family % 2 == 0: return _b('*', _b('/', _n(a*b), _n(b)), _n(c))
            return _b('/', _b('*', _n(a), _n(b)), _n(c))
        if family % 2 == 0:
            return _b('*', _b('/', _g(_b('*', _n(a), _n(b))), _n(c)), _n(d))
        return _b('/', _g(_b('*', _n(a), _n(b))), _g(_b('*', _n(c), _n(d))))
    return _bounded(build, (81, 100, 1000)[level], integer=True)


def _mixed(level, family):
    if level == 0:
        op = ('+', '-', '*', '/')[family % 4]
        if op in ('*', '/'):
            return _mul_div(0, 0 if op == '*' else 1)
        a, b = sorted([random.randint(1, 20), random.randint(1, 20)], reverse=True)
        if op == '+': b = min(b, 20-a)
        return _b(op, _n(a), _n(b))
    def build():
        a, b, c, d = [random.randint(2, 9) for _ in range(4)]
        if level == 1:
            k = family % 4
            if k == 0: return _b('+', _n(random.randint(1, 40)), _b('*', _n(b), _n(c)))
            if k == 1: return _b('-', _b('*', _n(a), _n(b)), _n(random.randint(1, a*b-1)))
            if k == 2:
                total=a*b;left=random.randint(1,total-1)
                return _b('/', _g(_b('+', _n(left), _n(total-left))), _n(b))
            return _b('+', _b('/', _n(a*b), _n(b)), _n(random.randint(1, 60)))
        k = family % 6
        if k == 0: return _b('-', _b('*', _g(_b('+', _n(random.randint(10,90)), _n(b))), _n(c)), _n(d))
        if k == 1: return _b('/', _b('*', _n(random.randint(10,99)), _g(_b('+', _n(b), _n(c)))), _n(d))
        if k == 2:
            start=random.randint(10,70);diff=a*b
            return _b('+', _b('/', _g(_b('-', _n(start+diff), _n(start))), _n(b)), _n(random.randint(10,300)))
        if k == 3: return _b('+', _n(random.randint(10,300)), _g(_b('-', _b('*', _n(b), _n(c)), _n(d))))
        if k == 4:
            total=a*b;left=random.randint(1,total-1)
            return _b('/', _g(_b('+', _n(left), _n(total-left))), _g(_b('-', _n(b+c), _n(c))))
        return _b('+', _g(_b('*', _n(random.randint(10,99)), _n(b))), _g(_b('/', _n(c*d), _n(d))))
    return _bounded(build, 100 if level == 1 else 1000, integer=True)


def _same_denominator(family):
    denominator = random.randint(2, 10)
    a, b = sorted((random.randrange(1, denominator), random.randrange(1, denominator)), reverse=True)
    left = ('number', Fraction(a, denominator), f'({a}/{denominator})')
    right = ('number', Fraction(b, denominator), f'({b}/{denominator})')
    return _b('+' if family % 2 == 0 else '-', left, right)


def _graded_arithmetic(topic, level, family):
    if level == 0 and topic == '整数':
        return _add_sub(0, family)
    if level == 0 and topic == '分数':
        return _same_denominator(family)

    if topic == '整数':
        a, b, c = (Fraction(random.randint(2, 20)) for _ in range(3))
    elif topic == '小数':
        scale = 10 if level == 0 else 100
        a, b, c = (Fraction(random.randint(1, 99), scale) for _ in range(3))
    else:
        denominator = random.choice((3, 5, 7, 9))
        a, b = (Fraction(random.randint(1, denominator - 1), denominator) for _ in range(2))
        c = Fraction(1, 2)

    def number(value):
        return _n(value, 'decimal' if topic == '小数' else 'integer')

    k = random.randint(2, 9)
    if level == 0:
        if family % 2 == 0:
            return _b('+', number(a), number(b))
        return _b('-', number(max(a, b)), number(min(a, b)))

    if level == 1:
        if family % 4 == 0:
            return _b('+', number(c), _b('*', number(a), _n(k)))
        if family % 4 == 1:
            return _b('-', _b('*', number(a + b), _n(k)), number(b))
        if family % 4 == 2:
            return _b('+', _b('/', number(a * k), _n(k)), number(c))
        return _b('-', _b('/', number((a + b) * k), _n(k)), number(b))

    # 每道困难题含负数和三步运算。先构造可整除的除法再组合。
    if family % 3 == 0:
        return _b('+', _b('/', _g(_b('-', number(-a * k), number(b * k))), _n(k)), number(b))
    if family % 3 == 1:
        return _b('-', _b('*', _g(_b('+', number(-a - b), number(b))), _n(k)), number(c))
    return _b('/', _b('*', _g(_b('+', number(-a - b), number(b))), _n(k * 2)), _n(-k))


def _arithmetic(topic, level, family):
    if topic in PRACTICE_TOPICS:
        return _graded_arithmetic(topic, level, family)
    return {'整数加减':_add_sub,'表内乘除':_mul_div,'四则混合':_mixed}[topic](level,family)


def _comparison(level, family):
    if level == 0:
        a=random.randint(1,19);delta=(-1,0,1)[family % 3]
        left,right=_n(a),_n(a+delta)
    else:
        left=_mixed(level,family)
        target=_value(left)
        relation=family % 3
        if relation == 1:
            if level == 1:
                k=min(target,random.randint(1,9));right=_b('+',_b('-',_n(target),_n(k)),_n(k))
            else:
                a,b=random.randint(1,9),random.randint(1,9)
                right=_b('-',_g(_b('+',_n(target),_n(a+b))),_g(_b('+',_n(a),_n(b))))
        else:
            for _ in range(500):
                right=_mixed(level,family+random.randint(0,9))
                if (relation == 0 and target < _value(right)) or (relation == 2 and target > _value(right)):break
            else:
                # 重新生成左右表达式，避免边界值使某一种关系无解。
                return _comparison(level,family+3)
    lv,rv=_value(left),_value(right)
    return {'text':f'{_render(left)} □ {_render(right)}（选择 >、< 或 =）',
            'answer':'>' if lv>rv else '<' if lv<rv else '=',
            'explanation':f'先分别计算两边：左边 = {lv}，右边 = {rv}，所以应填'+('>' if lv>rv else '<' if lv<rv else '='),
            'type':'compare','operators':_ops(left)+_ops(right),'operator_count':len(_ops(left))+len(_ops(right))}


_POINT24={
 0:[([1,2,3,4],'1×2×3×4'),([2,2,2,3],'2×2×2×3'),([4,6,6,8],'4+6+6+8'),([3,5,7,9],'3+5+7+9')],
 1:[([1,2,3,8],'8×3×(2−1)'),([2,3,4,6],'(6+4−2)×3'),([2,4,6,8],'8×6÷(4−2)')],
 2:[([3,3,8,8],'8÷(3−8÷3)'),([1,5,5,5],'5×(5−1÷5)'),([1,3,4,6],'6÷(1−3÷4)'),([3,3,7,7],'7×(3+3÷7)'),([2,2,3,9],'(2+2÷3)×9')]
}


def _pattern(level, family):
    a=random.randint(1,10)
    if level == 0:
        k=random.randint(1,5);seq=[a+i*k for i in range(4)];answer=a+4*k;why=f'每次增加{k}'
    elif level == 1:
        k=random.randint(2,3);seq=[a*k**i for i in range(4)];answer=a*k**4;why=f'每次乘{k}'
    elif family % 2 == 0:
        first,inc=random.randint(1,5),random.randint(1,4);seq=[a]
        for i in range(3):seq.append(seq[-1]+first+i*inc)
        answer=seq[-1]+first+3*inc;why=f'相邻差依次为{first}、{first+inc}、{first+2*inc}，下一次增加{first+3*inc}'
    else:
        x,y=random.sample(range(2,8),2);seq=[a]
        for i in range(4):seq.append(seq[-1]+(x if i%2==0 else y))
        answer=seq[-1]+x;why=f'依次交替增加{x}和{y}，下一次增加{x}'
    return {'text':'、'.join(map(str,seq))+'、？','answer':str(answer),'explanation':why,'pattern_kind':('等差','等比','差值变化或交替')[level]}


def _unit(level, family):
    large,small,k=random.choice([('米','厘米',100),('千克','克',1000),('小时','分钟',60),('元','角',10)])
    a,b=random.randint(1,9),random.randint(1,k-1)
    if level == 0:
        return {'text':f'{a}{large} = ？{small}','answer':str(a*k),'explanation':f'1{large}={k}{small}，{a}×{k}={a*k}'}
    if level == 1:
        if family % 2 == 0:
            return {'text':f'{a}{large}{b}{small} = ？{small}','answer':str(a*k+b),'explanation':f'{a}×{k}+{b}={a*k+b}'}
        # 使用半个单位保证60进制也得到有限小数。
        value=Fraction(a*2+1,2);total=int(value*k)
        return {'text':f'{total}{small} = ？{large}','answer':str(value),'explanation':f'{total}÷{k}={_decimal(value)}'}
    c,d=random.randint(1,9),random.randint(1,k-1)
    if family % 2 == 0:
        total=(a+c)*k+b+d
        return {'text':f'{a}{large}{b}{small} + {c}{large}{d}{small} = ？{small}','answer':str(total),'explanation':f'先统一单位，再相加：{a}×{k}+{b}+{c}×{k}+{d}={total}'}
    l,r=max(a*k+b,c*k+d),min(a*k+b,c*k+d)
    return {'text':f'{l//k}{large}{l%k}{small} − {r//k}{large}{r%k}{small} = ？{small}','answer':str(l-r),'explanation':f'先统一单位，再相减：{l}−{r}={l-r}'}


def generate_questions(r, game=None):
    topic=r.get('topic','整数');difficulty=r.get('difficulty','简单')
    if topic not in TOPICS or difficulty not in DIFFICULTIES:raise ValueError('不支持的题型或难度')
    count=r.get('count',10)
    if type(count) is not int or not 1<=count<=30:raise ValueError('题量必须在1至30之间')
    if game is not None and game not in GAMES:raise ValueError('不支持的游戏')
    level=DIFFICULTIES.index(difficulty);offset=random.randrange(12);out=[];seen=set()
    for i in range(count):
        for _ in range(80):
            family=i+offset
            q={'id':i+1,'points':10,'topic':topic,'difficulty':difficulty,'type':'fill','grade':'通用','options':'[]','generator_version':VERSION}
            if game=='24点':
                nums,sol=random.choice(_POINT24[level]);q.update(text='用这四个数字算出24：'+'、'.join(map(str,nums)),answer='24',type='24',numbers=nums.copy(),explanation='参考算式：'+sol)
            elif game=='找规律':q.update(_pattern(level,family))
            elif game=='单位换算':q.update(_unit(level,family))
            elif game=='比大小' or topic=='比大小':q.update(_comparison(level,family))
            else:
                expr=_arithmetic(topic,level,family);answer=_value(expr)
                q.update(text=_render(expr)+' = ？',answer=_decimal(answer) if topic=='小数' else str(answer),explanation=_explanation(expr,'decimal' if topic=='小数' else 'fraction'),operators=_ops(expr),operator_count=len(_ops(expr)))
            if game:q['topic']=game
            if q['text'] not in seen or game=='24点':break
        seen.add(q['text']);out.append(q)
    return out
