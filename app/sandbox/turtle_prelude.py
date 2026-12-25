"""Headless CPython turtle prelude for ЕГЭ №6 without rebuilding the sandbox image.

Injected only when user code imports `turtle`. Works strictly inside PYTHON_RUNNER's
restricted `safe_builtins` (no `json`, `sys`, `os`, or `exec` required) and writes
compact grouped vector JSON to `__bt_vec__.json` so up to 50,000 dots and 30,000
segments are returned cleanly via `created_files` without polluting `stdout`.
"""
from __future__ import annotations

import base64
import json
import re
from typing import Any

TURTLE_DATA_FILENAME = "__bt_vec__.json"
_MAX_TURTLE_JSON_BYTES = 1_900_000

_TURTLE_IMPORT_LINE_RE = re.compile(
    r"^([ \t]*)(?:from[ \t]+turtle[ \t]+import[ \t]+([^\n#]+)|import[ \t]+turtle(?:[ \t]+as[ \t]+([A-Za-z_]\w*))?)[ \t]*(?:#.*)?$",
    re.MULTILINE,
)

_TURTLE_USAGE_RE = re.compile(
    r"(?:^\s*(?:from\s+turtle\s+import|import\s+turtle)\b)",
    re.MULTILINE,
)

_PUBLIC_NAMES = (
    "Turtle", "Screen", "fd", "forward", "bk", "back", "backward",
    "lt", "left", "rt", "right", "goto", "setpos", "setposition",
    "setx", "sety", "seth", "setheading", "home", "up", "pu", "penup",
    "down", "pd", "pendown", "isdown", "dot", "circle", "color",
    "pencolor", "fillcolor", "pensize", "width", "begin_fill", "end_fill",
    "tracer", "update", "speed", "screensize", "setup", "setworldcoordinates",
    "title", "shape", "shapesize", "turtlesize", "hideturtle", "ht",
    "showturtle", "st", "stamp", "write", "heading", "xcor", "ycor",
    "pos", "position", "distance", "towards", "clear", "reset",
    "done", "mainloop", "exitonclick", "bgcolor", "mode", "radians", "degrees",
    "bye", "colormode",
)

# Pure safe_builtins-compatible headless turtle shim (~6.5 KB compact).
_PRELUDE_SRC = r'''__name__='__main__'
import math as _bm
def _br(v):
    r=round(float(v),2)
    return int(r) if r==int(r) else r
def _bj(s):
    return '"'+str(s).replace('\\','\\\\').replace('"','\\"').replace('\n','\\n').replace('\r','\\r').replace('\t','\\t')+'"'
class _BTMod:
    def __init__(self):
        self.L=[];self.P=[];self.D={};self.T=[];self.pal=[];self.pm={};self.bg='white';self.dflt=None;self.x0=None;self.y0=None;self.x1=None;self.y1=None;self.dn=False;self.cm=1.0;self.mdeg=360.0
    def _ci(self,c):
        if isinstance(c,(tuple,list)) and len(c)==3:
            k=255.0 if (self.cm>1.5 or max(c)>1.0) else 1.0
            r=int(max(0,min(255,round(c[0]*255.0/k))))
            g=int(max(0,min(255,round(c[1]*255.0/k))))
            b=int(max(0,min(255,round(c[2]*255.0/k))))
            c=f'#{r:02x}{g:02x}{b:02x}'
        cs=str(c or 'black').strip()
        if cs not in self.pm:
            self.pm[cs]=len(self.pal);self.pal.append(cs)
        return self.pm[cs]
    def _bb(self,x,y,pad=0.0):
        if self.x0 is None:
            self.x0=x-pad;self.x1=x+pad;self.y0=y-pad;self.y1=y+pad
        else:
            if x-pad<self.x0:self.x0=x-pad
            if x+pad>self.x1:self.x1=x+pad
            if y-pad<self.y0:self.y0=y-pad
            if y+pad>self.y1:self.y1=y+pad
    def _mk_t(self):
        M=self
        class _BT:
            def __init__(self):
                self.x=0.0;self.y=0.0;self.h=0.0;self._dn=True;self._pc='black';self._fc='black';self._pw=1.0;self._fl=False;self._fp=[]
            def _to(self,nx,ny):
                nx=float(nx);ny=float(ny)
                if self._dn and len(M.L)<30000:
                    M.L.append((_br(self.x),_br(self.y),_br(nx),_br(ny),_br(self._pw),M._ci(self._pc)))
                    M._bb(self.x,self.y,self._pw);M._bb(nx,ny,self._pw)
                self.x=nx;self.y=ny
                if self._fl and len(self._fp)<10000:
                    self._fp.append(_br(nx));self._fp.append(_br(ny))
            def forward(self,d):
                rad=_bm.radians(self.h)
                self._to(self.x+_bm.cos(rad)*float(d),self.y+_bm.sin(rad)*float(d))
            fd=forward
            def backward(self,d):self.forward(-float(d))
            bk=back=backward
            def right(self,a):self.h-=float(a)*(360.0/M.mdeg)
            rt=right
            def left(self,a):self.h+=float(a)*(360.0/M.mdeg)
            lt=left
            def goto(self,x,y=None):
                if y is None:x,y=x
                self._to(x,y)
            setpos=setposition=goto
            def setx(self,x):self._to(x,self.y)
            def sety(self,y):self._to(self.x,y)
            def home(self):self._to(0.0,0.0);self.h=0.0
            def setheading(self,a):self.h=float(a)*(360.0/M.mdeg)
            seth=setheading
            def heading(self):return self.h*(M.mdeg/360.0)%M.mdeg
            def penup(self):self._dn=False
            pu=up=penup
            def pendown(self):self._dn=True
            pd=down=pendown
            def isdown(self):return self._dn
            def xcor(self):return self.x
            def ycor(self):return self.y
            def position(self):return (self.x,self.y)
            pos=position
            def distance(self,x,y=None):
                if y is None:
                    try:x,y=x.x,x.y
                    except AttributeError:x,y=x
                return _bm.hypot(float(x)-self.x,float(y)-self.y)
            def towards(self,x,y=None):
                if y is None:
                    try:x,y=x.x,x.y
                    except AttributeError:x,y=x
                return (_bm.degrees(_bm.atan2(float(y)-self.y,float(x)-self.x))*(M.mdeg/360.0))%M.mdeg
            def color(self,*a):
                if not a:return (self._pc,self._fc)
                if len(a)==1:self._pc=a[0];self._fc=a[0]
                elif len(a)==2:self._pc=a[0];self._fc=a[1]
                else:self._pc=(a[0],a[1],a[2]);self._fc=self._pc
            def pencolor(self,*a):
                if not a:return self._pc
                self._pc=a[0] if len(a)==1 else (a[0],a[1],a[2])
            def fillcolor(self,*a):
                if not a:return self._fc
                self._fc=a[0] if len(a)==1 else (a[0],a[1],a[2])
            def pensize(self,w=None):
                if w is None:return self._pw
                self._pw=max(0.5,float(w))
            width=pensize
            def begin_fill(self):self._fl=True;self._fp=[_br(self.x),_br(self.y)]
            def end_fill(self):
                if self._fl and len(self._fp)>=6 and len(M.P)<1000:
                    M.P.append((M._ci(self._fc),list(self._fp)))
                self._fl=False;self._fp=[]
            def dot(self,size=None,*c):
                sz=max(1.0,float(size if size is not None else max(self._pw+4.0,2.0*self._pw)))
                col=c[0] if len(c)==1 else (c if len(c)==3 else self._pc)
                ci=M._ci(col);k=(_br(sz/2.0),ci)
                arr=M.D.get(k)
                if arr is None:arr=[];M.D[k]=arr
                if len(arr)<100000:
                    arr.append(_br(self.x));arr.append(_br(self.y));M._bb(self.x,self.y,sz/2.0)
            def circle(self,r,extent=None,steps=None):
                r=float(r);ex=360.0 if extent is None else float(extent)
                if r==0:return
                st=int(steps) if steps else max(12,min(72,int(abs(ex)/6)+1))
                w=ex/st
                l=2.0*abs(r)*_bm.sin(_bm.radians(abs(w)/2.0))
                turn=self.left if r>0 else self.right
                for _ in range(st):
                    turn(w/2.0);self.forward(l);turn(w/2.0)
            def stamp(self):self.dot(max(6.0,self._pw*3.0),self._fc);return 1
            def write(self,arg,move=False,align='left',font=None):
                M.T.append((_br(self.x),_br(self.y),str(arg)[:80],M._ci(self._pc)));M._bb(self.x,self.y,6.0)
            def speed(self,*a,**k):return 0
            def shape(self,*a,**k):return 'classic'
            def shapesize(self,*a,**k):return (1,1,1)
            turtlesize=shapesize
            def hideturtle(self):pass
            ht=hideturtle
            def showturtle(self):pass
            st=showturtle
            def clear(self):M.L.clear();M.P.clear();M.D.clear();M.T.clear()
            def reset(self):self.clear();self.home();self.h=0.0
        return _BT
    def _df(self):
        if self.dflt is None:self.dflt=self._mk_t()()
        return self.dflt
    def Turtle(self):return self._mk_t()()
    def Screen(self):
        M=self
        class _BS:
            def tracer(self,*a,**k):pass
            def update(self,*a,**k):pass
            def screensize(self,*a,**k):return (400,300)
            def setup(self,*a,**k):pass
            def setworldcoordinates(self,*a,**k):pass
            def title(self,*a,**k):pass
            def bgcolor(self,*a):
                if a:M.bg=str(a[0])
                return M.bg
            def colormode(self,c=None):
                if c is None:return M.cm
                M.cm=float(c)
            def exitonclick(self):M._export()
            def mainloop(self):M._export()
            def bye(self):M._export()
            def clear(self):M.L.clear();M.P.clear();M.D.clear();M.T.clear()
            def reset(self):self.clear()
        return _BS()
    def tracer(self,*a,**k):pass
    def update(self,*a,**k):pass
    def screensize(self,*a,**k):return (400,300)
    def setup(self,*a,**k):pass
    def setworldcoordinates(self,*a,**k):pass
    def title(self,*a,**k):pass
    def colormode(self,c=None):
        if c is None:return self.cm
        self.cm=float(c)
    def bgcolor(self,*a):
        if a:self.bg=str(a[0])
        return self.bg
    def mode(self,*a):return 'standard'
    def radians(self):self.mdeg=2.0*_bm.pi
    def degrees(self,full=360.0):self.mdeg=float(full)
    def done(self):self._export()
    mainloop=exitonclick=bye=done
    def __getattr__(self,n):
        d=self._df();cls=type(d);m=cls.__dict__.get(n)
        if m is not None:return m.__get__(d,cls) if callable(m) else m
        raise AttributeError(n)
    def _export(self):
        if self.dn:return
        if not (self.L or self.P or self.D or self.T):return
        self.dn=True
        bb=[_br(self.x0 or 0),_br(self.y0 or 0),_br(self.x1 or 0),_br(self.y1 or 0)]
        dc=sum(len(v)//2 for v in self.D.values())
        f=open('__bt_vec__.json','w',encoding='utf-8')
        try:
            f.write('{"bg":'+_bj(self.bg)+',"bbox":'+str(bb)+',"palette":['+','.join(_bj(c) for c in self.pal)+'],"lines":[')
            for i,ln in enumerate(self.L):
                if i:f.write(',')
                f.write('['+','.join(str(v) for v in ln)+']')
            f.write('],"polygons":[')
            for i,(ci,pts) in enumerate(self.P):
                if i:f.write(',')
                f.write('{"c":'+str(ci)+',"pts":['+','.join(str(v) for v in pts)+']}')
            f.write('],"dots":[')
            for i,((rad,ci),arr) in enumerate(self.D.items()):
                if i:f.write(',')
                f.write('['+str(rad)+','+str(ci)+','+','.join(str(v) for v in arr)+']')
            f.write('],"texts":[')
            for i,(tx,ty,ts,tc) in enumerate(self.T):
                if i:f.write(',')
                f.write('['+str(tx)+','+str(ty)+','+_bj(ts)+','+str(tc)+']')
            f.write('],"stats":{"lines":'+str(len(self.L))+',"dots":'+str(dc)+',"polygons":'+str(len(self.P))+'}}')
        finally:
            f.close()
_bt=_BTMod()
'''

_STAR_EXPORT = "\n".join(f"{name}=_bt.{name}" for name in _PUBLIC_NAMES)


def has_turtle_usage(code: str) -> bool:
    return bool(code and _TURTLE_USAGE_RE.search(code))


def prepare_turtle_code(code: str) -> tuple[str, bool]:
    """If `code` imports `turtle`, inject the headless shim and rewrite imports."""
    if not has_turtle_usage(code):
        return code, False

    def _repl(match: re.Match[str]) -> str:
        indent = match.group(1) or ""
        from_items = match.group(2)
        alias = match.group(3)
        if from_items is not None:
            raw = from_items.strip()
            if raw == "*":
                return "\n".join(f"{indent}{name} = _bt.{name}" for name in _PUBLIC_NAMES)
            stmts = []
            for part in raw.split(","):
                item = part.strip()
                if not item:
                    continue
                if " as " in item:
                    src_name, dst_name = (x.strip() for x in item.split(" as ", 1))
                else:
                    src_name, dst_name = item, item
                if src_name.isidentifier() and dst_name.isidentifier():
                    stmts.append(f"{indent}{dst_name} = _bt.{src_name}")
            return "\n".join(stmts) if stmts else f"{indent}pass"
        target = alias.strip() if alias else "turtle"
        return f"{indent}{target} = _bt"

    rewritten = _TURTLE_IMPORT_LINE_RE.sub(_repl, code)
    # Also note: keep `"turtle"` substring so python_sandbox_entry treats it as turtle run if needed
    full_code = f"{_PRELUDE_SRC}\n# turtle shim active\n{rewritten}\n_bt._export()\n"
    return full_code, True


def detect_turtle_image_mime(b64_data: str | None) -> str | None:
    if not b64_data:
        return None
    try:
        head = base64.b64decode(b64_data[:128] + "===")
        stripped = head.lstrip()
        if stripped.startswith(b"<svg") or stripped.startswith(b"<?xml"):
            return "image/svg+xml"
    except Exception:
        pass
    return "image/png"


def extract_turtle_payload(run_result: dict[str, Any], *, used_prelude: bool = False) -> dict[str, Any]:
    """Strip internal `__bt_vec__.json` out of created_files and parse `turtle_data`."""
    raw_created = run_result.get("created_files") or []
    clean_created = []
    turtle_data = None
    for item in raw_created:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if name == TURTLE_DATA_FILENAME:
            b64_content = item.get("content_b64") or ""
            try:
                raw_bytes = base64.b64decode(b64_content, validate=True)
                if len(raw_bytes) <= _MAX_TURTLE_JSON_BYTES:
                    parsed = json.loads(raw_bytes.decode("utf-8"))
                    if isinstance(parsed, dict):
                        turtle_data = parsed
            except Exception:
                turtle_data = None
            continue
        clean_created.append(item)

    stdout = str(run_result.get("stdout") or "")
    if turtle_data and stdout.strip() == "[turtle] Код выполнен. В программе нет видимых линий или точек.":
        stdout = ""

    turtle_b64 = run_result.get("turtle_b64")
    if used_prelude and turtle_data:
        turtle_b64 = None
    turtle_mime = detect_turtle_image_mime(turtle_b64)

    return {
        "stdout": stdout,
        "stderr": str(run_result.get("stderr") or ""),
        "turtle_data": turtle_data,
        "turtle_b64": turtle_b64,
        "turtle_mime": turtle_mime,
        "created_files": clean_created,
    }
