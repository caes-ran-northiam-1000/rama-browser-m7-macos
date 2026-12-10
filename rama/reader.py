"""Reader Mode: extract the article (or just the selected text) and show it in a
clean, configurable reading view."""
import html as _html
import json

from . import state
from .util import pref_json, set_json

EXTRACT_JS = r"""
(function(selectionOnly){
function esc(s){return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}
function abs(u){try{return new URL(u,document.baseURI).href}catch(e){return ''}}
function inline(n){
 var o='';
 n.childNodes.forEach(function(c){
  if(c.nodeType===3){o+=esc(c.nodeValue);return;}
  if(c.nodeType!==1)return;
  var t=c.tagName.toLowerCase();
  if(['script','style','noscript','svg','button','form','iframe'].indexOf(t)>=0)return;
  if(t==='a'&&c.href){o+='<a href="'+esc(abs(c.getAttribute('href')))+'">'+inline(c)+'</a>';}
  else if(['b','strong','i','em','u','sub','sup','code','mark','small'].indexOf(t)>=0){o+='<'+t+'>'+inline(c)+'</'+t+'>';}
  else if(t==='br'){o+='<br>';}
  else if(t==='img'&&selectionOnly){o+=imgTag(c);}
  else{o+=inline(c);}
 });return o;
}
function imgTag(i){var s=i.currentSrc||i.src;if(!s)return '';return '<img src="'+esc(abs(s))+'" alt="'+esc(i.alt||'')+'">';}
var root=null,selHtml=null;
var sel=window.getSelection();
if(selectionOnly&&sel&&sel.rangeCount&&sel.toString().trim()){
 var d=document.createElement('div');
 for(var i=0;i<sel.rangeCount;i++)d.appendChild(sel.getRangeAt(i).cloneContents());
 root=d;
}else{
 selectionOnly=false;
 var best=0,cands=document.querySelectorAll('article,main,[role=main],.post,.entry-content,.article-body,.post-content,#content,#main');
 cands.forEach(function(c){var s=0;c.querySelectorAll('p').forEach(function(p){s+=p.textContent.trim().length});if(s>best){best=s;root=c}});
 if(!root){root=document.body;}
}
var out=[],text=[],seen=new Set();
var sels='h1,h2,h3,h4,p,ul,ol,blockquote,pre,figure,img,hr';
var nodes=root.querySelectorAll(sels);
if(!nodes.length&&selectionOnly){out.push('<p>'+esc(sel.toString())+'</p>');text.push(sel.toString());}
nodes.forEach(function(n){
 var a=n.parentElement,skip=false;
 while(a&&a!==root.parentElement){if(seen.has(a)){skip=true;break}a=a.parentElement}
 if(skip)return;
 if(n.closest('nav,footer,aside,header,form,[role=navigation],[role=complementary],.comments,.share,.related,.advert,.ad'))if(!selectionOnly)return;
 var t=n.tagName.toLowerCase(),h='';
 if(t==='p'){var s=n.textContent.trim();if(s.length<(selectionOnly?1:25))return;h='<p>'+inline(n)+'</p>';text.push(s);}
 else if(/^h[1-4]$/.test(t)){var s=n.textContent.trim();if(!s||s.length>200)return;h='<'+t+'>'+esc(s)+'</'+t+'>';text.push(s);}
 else if(t==='ul'||t==='ol'){var li=[];n.querySelectorAll(':scope>li').forEach(function(l){var s=l.textContent.trim();if(s){li.push('<li>'+inline(l)+'</li>');text.push(s);}});if(!li.length)return;h='<'+t+'>'+li.join('')+'</'+t+'>';}
 else if(t==='blockquote'){var s=n.textContent.trim();if(!s)return;h='<blockquote>'+inline(n)+'</blockquote>';text.push(s);}
 else if(t==='pre'){h='<pre>'+esc(n.textContent)+'</pre>';}
 else if(t==='hr'){h='<hr>';}
 else if(t==='figure'){var im=n.querySelector('img');if(!im)return;var cap=n.querySelector('figcaption');h='<figure>'+imgTag(im)+(cap?'<figcaption>'+esc(cap.textContent.trim())+'</figcaption>':'')+'</figure>';}
 else if(t==='img'){if(n.closest('figure'))return;if(!selectionOnly&&(n.naturalWidth&&n.naturalWidth<200))return;h='<figure>'+imgTag(n)+'</figure>';}
 if(h){out.push(h);seen.add(n);}
});
function meta(n){var m=document.querySelector('meta[name="'+n+'"],meta[property="'+n+'"]');return m?m.content:''}
var title=(document.querySelector('h1')||{}).textContent||document.title||'';
return JSON.stringify({title:title.trim()||document.title,byline:meta('author')||meta('article:author')||'',
 site:meta('og:site_name')||location.hostname,url:location.href,selection:selectionOnly,
 html:out.join('\n'),text:text.join('\n\n')});
})
"""


def extract_script(selection_only):
    return "(%s)(%s)" % (EXTRACT_JS.strip(), "true" if selection_only else "false")


def has_readable_content(data):
    """Require meaningful extracted text before replacing a normal page."""
    text = data.get("text", "").strip()
    if data.get("selection"):
        return bool(text)
    return len(text) >= 40 and bool(data.get("html", "").strip())


DEFAULT_PREFS = {"theme": "auto", "font": "serif", "fstyle": "regular", "size": 20,
                 "line": 1.7, "width": 700}


def prefs():
    p = dict(DEFAULT_PREFS)
    p.update(pref_json("reader_prefs", {}))
    return p


def save_prefs(p):
    set_json("reader_prefs", {k: p[k] for k in DEFAULT_PREFS if k in p})


PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>%(title)s</title>
<meta name="viewport" content="width=device-width,initial-scale=1"><style>
:root{--bg:#f6f7f9;--fg:#252a30;--dim:#5e6772;--acc:%(accent)s;--bar:#ffffff;--bd:#c7cdd5;
 --fam:Georgia,'Iowan Old Style','Times New Roman',serif;--size:20px;--lh:1.7;--w:700px}
html[data-t=sepia]{--bg:#f4ecd8;--fg:#433422;--dim:#766a55;--bar:#fffaf0;--bd:#c5b99f}
html[data-t=dark]{--bg:#1b1e22;--fg:#f2f4f7;--dim:#c0c6ce;--bar:#323941;--bd:#5c646e}
html[data-t=black]{--bg:#000;--fg:#f2f4f7;--dim:#c0c6ce;--bar:#252a30;--bd:#5c646e}
@media(prefers-color-scheme:dark){html[data-t=auto]{--bg:#1b1e22;--fg:#f2f4f7;--dim:#c0c6ce;--bar:#323941;--bd:#5c646e}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);transition:background .5s,color .5s;
 font-family:-apple-system,'Helvetica Neue',sans-serif}
#prog{position:fixed;top:0;left:0;height:3px;width:0;background:var(--acc);z-index:20;transition:width .12s}
#bar{position:fixed;top:14px;left:50%%;transform:translate(-50%%,-90px);z-index:10;display:flex;gap:4px;align-items:center;
 padding:6px 10px;border-radius:22px;background:var(--bar);
 border:1px solid var(--bd);
 animation:drop .9s .15s cubic-bezier(.34,1.56,.64,1) forwards;transition:transform .5s cubic-bezier(.34,1.56,.64,1)}
body.idle #bar{transform:translate(-50%%,-90px)}
@keyframes drop{to{transform:translate(-50%%,0)}}
#bar button,#bar select{font:600 13px -apple-system,sans-serif;color:var(--fg);background:var(--bar);border:0;border-radius:12px;
 padding:7px 10px;cursor:pointer;transition:transform .35s cubic-bezier(.34,1.56,.64,1),background .2s}
#bar button:hover,#bar select:hover{background:var(--bd);transform:scale(1.1)}#bar button:active{transform:scale(.92)}
#bar button.on{background:var(--acc);color:#fff}
.dd{position:relative}
.dd>button::after{content:'\25BE';margin-left:6px;font-size:10px;color:var(--dim)}
.dd .menu{display:none;position:absolute;top:calc(100%% + 10px);left:50%%;transform:translateX(-50%%);min-width:140px;z-index:30;
 padding:6px;border-radius:16px;background:var(--bar);
 border:1px solid var(--bd)}
.dd.open .menu{display:block}
#bar .dd .menu button{display:block;width:100%%;text-align:left;border-radius:11px;padding:8px 12px;white-space:nowrap;font-weight:500}
#bar .dd .menu button:hover{transform:none;background:var(--bd)}
#bar .dd .menu button.sel{background:var(--acc);color:#fff}
#bar i{width:1px;height:20px;background:var(--bd);margin:0 4px}
article{max-width:var(--w);margin:0 auto;padding:110px 28px 140px;font-family:var(--fam);font-size:var(--size);font-weight:var(--fw,400);font-style:var(--fs,normal);line-height:var(--lh);
 transition:max-width .5s cubic-bezier(.34,1.56,.64,1)}
article>*{animation:rise .7s cubic-bezier(.34,1.3,.64,1) both}
@keyframes rise{from{transform:translateY(18px)}}
h1.t{font-size:2.1em;line-height:1.2;margin:0 0 .3em;letter-spacing:-.02em}
.meta{font:500 .62em -apple-system,sans-serif;color:var(--dim);margin-bottom:2.2em;display:flex;gap:.8em;flex-wrap:wrap}
.meta a{color:var(--dim)}
h2,h3,h4{line-height:1.25;margin:1.6em 0 .5em}p{margin:0 0 1.15em}
a{color:var(--acc)}img{max-width:100%%;height:auto;border-radius:14px;display:block;margin:1.2em auto}
figure{margin:1.4em 0}figcaption{font:.62em -apple-system,sans-serif;color:var(--dim);text-align:center}
blockquote{margin:1.2em 0;padding:.2em 1.2em;border-left:3px solid var(--acc);color:var(--dim)}
pre{background:var(--bd);padding:1em;border-radius:12px;overflow:auto;font-size:.8em}hr{border:0;border-top:1px solid var(--bd);margin:2em 0}
.sel{display:inline-block;font:600 .55em -apple-system,sans-serif;background:var(--acc);color:#fff;border-radius:10px;padding:3px 10px;margin-bottom:1em}
</style></head><body><div id="prog"></div>
<div id="bar">
 <div class="dd" id="d-font"><button type="button"></button><div class="menu"></div></div>
 <div class="dd" id="d-style"><button type="button"></button><div class="menu"></div></div>
 <div class="dd" id="d-size"><button type="button"></button><div class="menu"></div></div>
 <div class="dd" id="d-width"><button type="button"></button><div class="menu"></div></div>
 <div class="dd" id="d-line"><button type="button"></button><div class="menu"></div></div><i></i>
 <button data-t="auto" title="Match system">Auto</button><button data-t="light">Light</button><button data-t="sepia">Sepia</button><button data-t="dark">Dark</button><button data-t="black">Black</button><i></i>
 <button id="b-say" title="Read aloud">🔊</button><button id="b-copy" title="Copy text">⧉</button><button id="b-print" title="Print">⎙</button><button id="b-orig" title="Open original page">↗</button>
</div>
<article id="art">%(body)s</article>
<script>
var P=%(prefs)s,FAM={serif:"Georgia,'Iowan Old Style',serif",sans:"-apple-system,'Helvetica Neue',sans-serif",mono:"'SF Mono',Menlo,monospace",round:"'SF Pro Rounded','Avenir Next',sans-serif"};
var R=document.documentElement,speaking=false;
function go(a,q){location.href='reader://act/'+a+(q?'?'+q:'')}
var STY={regular:['Regular','400','normal'],bold:['Bold','700','normal'],italic:['Italic','400','italic'],bolditalic:['Bold Italic','700','italic']};
var DD={
 'd-font':{key:'font',label:'Font',opts:[['serif','Serif'],['sans','Sans'],['mono','Mono'],['round','Rounded']]},
 'd-style':{key:'fstyle',label:'Style',opts:[['regular','Regular'],['bold','Bold'],['italic','Italic'],['bolditalic','Bold Italic']]},
 'd-size':{key:'size',label:'Size',num:1,opts:[[14,'14'],[16,'16'],[18,'18'],[20,'20'],[22,'22'],[24,'24'],[28,'28'],[32,'32']]},
 'd-width':{key:'width',label:'Width',num:1,opts:[[560,'Narrow'],[700,'Medium'],[880,'Wide']]},
 'd-line':{key:'line',label:'Spacing',num:1,opts:[[1.45,'Tight'],[1.7,'Normal'],[2,'Loose']]}};
function drawDD(){Object.keys(DD).forEach(function(id){var d=DD[id],el=document.getElementById(id),cur=P[d.key],name=d.opts[0][1];
 var m='';d.opts.forEach(function(o){var on=String(o[0])===String(cur);if(on)name=o[1];
  m+='<button type="button" class="'+(on?'sel':'')+'" data-v="'+o[0]+'">'+o[1]+'</button>'});
 var b=el.querySelector('button'),menu=el.querySelector('.menu');b.textContent=d.label+': '+name;b.title=d.label;menu.innerHTML=m;
 b.onclick=function(e){e.stopPropagation();var was=el.classList.contains('open');closeDD();if(!was)el.classList.add('open')};
 menu.querySelectorAll('button').forEach(function(x){x.onclick=function(e){e.stopPropagation();P[d.key]=d.num?+x.dataset.v:x.dataset.v;closeDD();save()}})})}
function closeDD(){document.querySelectorAll('.dd.open').forEach(function(e){e.classList.remove('open')})}
addEventListener('click',closeDD);
function apply(){R.dataset.t=P.theme;R.style.setProperty('--fam',FAM[P.font]);R.style.setProperty('--size',P.size+'px');
 var st=STY[P.fstyle]||STY.regular;R.style.setProperty('--fw',st[1]);R.style.setProperty('--fs',st[2]);
 R.style.setProperty('--lh',P.line);R.style.setProperty('--w',P.width+'px');
 document.querySelectorAll('[data-t]').forEach(function(b){b.classList.toggle('on',b.dataset.t===P.theme)});drawDD()}
function save(){apply();go('prefs','j='+encodeURIComponent(JSON.stringify(P)))}
document.querySelectorAll('[data-t]').forEach(function(b){b.onclick=function(){P.theme=b.dataset.t;save()}});
document.getElementById('b-say').onclick=function(){speaking=!speaking;this.classList.toggle('on',speaking);go(speaking?'speak':'stop')};
document.getElementById('b-copy').onclick=function(){go('copy')};
document.getElementById('b-print').onclick=function(){window.print()};
document.getElementById('b-orig').onclick=function(){go('original')};
var idle;function wake(){document.body.classList.remove('idle');clearTimeout(idle);idle=setTimeout(function(){if(scrollY>200)document.body.classList.add('idle')},2600)}
addEventListener('mousemove',wake);
addEventListener('scroll',function(){var h=document.documentElement;document.getElementById('prog').style.width=(100*scrollY/Math.max(1,h.scrollHeight-innerHeight))+'%%'});
addEventListener('keydown',function(e){if(e.key==='+'||e.key==='='){P.size=Math.min(40,P.size+2);save()}if(e.key==='-'){P.size=Math.max(13,P.size-2);save()}});
apply();wake();
document.querySelectorAll('#art>*').forEach(function(n,i){n.style.animationDelay=Math.min(i*45,900)+'ms'});
</script></body></html>"""


def build_page(data):
    words = len(data.get("text", "").split())
    mins = max(1, round(words / 230))
    meta = []
    if data.get("byline"):
        meta.append(_html.escape(data["byline"]))
    meta.append(_html.escape(data.get("site", "")))
    meta.append("%d min read · %d words" % (mins, words))
    body = ""
    if data.get("selection"):
        body += '<div class="sel">Selected text</div>'
    body += '<h1 class="t">%s</h1><div class="meta">%s <a href="%s">source</a></div>' % (
        _html.escape(data.get("title", "")), " · ".join(meta),
        _html.escape(data.get("url", ""), quote=True))
    body += data.get("html") or "<p>No readable content was found on this page.</p>"
    return PAGE % {"title": _html.escape(data.get("title", "Reader")),
                   "accent": state.THEME.get("accent", "#0a84ff"),
                   "body": body, "prefs": json.dumps(prefs())}
