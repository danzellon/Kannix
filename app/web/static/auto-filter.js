/* Auto-apply for search / filter forms.
   Submits the same GET form the Search / Apply / Filter button used to submit,
   so the server receives exactly the same request; only the trigger changes.
   - selects, checkboxes, dates: apply on change
   - text / number fields: apply after a short typing pause (or on Enter)
   - focus and caret are restored after the page reloads
   Opt-outs: form[data-auto-filter="off"], field[data-auto-filter="skip"].
   A form with data-auto-require="name" waits until that field has a value. */
(function(){'use strict';
var FORMS='form.filter-bar,form.analytics-filters,form.invoice-filters';
var KEY='kaanixAutoFilterFocus';
var TYPE_DELAY=350,PICK_DELAY=150;

function managed(form){
  if(!form||form.dataset.autoFilter==='off'||form.id==='dash-filters'||form.dataset.liveSearch)return false;
  var m=(form.getAttribute('method')||'get').toLowerCase();
  return m==='get';
}
function fields(form){return Array.prototype.slice.call(form.querySelectorAll('input,select,textarea'))}
function allForms(){return Array.prototype.slice.call(document.querySelectorAll(FORMS))}
function isTexty(el){return el.tagName==='TEXTAREA'||(el.tagName==='INPUT'&&/^(text|search|number|tel|email|)$/i.test(el.getAttribute('type')||''))}

function hideButtons(form){
  form.querySelectorAll('button:not([type]),button[type="submit"],input[type="submit"]').forEach(function(b){
    b.style.setProperty('display','none','important');b.setAttribute('aria-hidden','true');b.tabIndex=-1;
    var p=b.parentElement;
    if(p&&p!==form&&p.classList.contains('fin-actions')&&!p.querySelector(':scope>:not([aria-hidden="true"])'))p.style.setProperty('display','none','important');
  });
}

function rememberFocus(form){
  var el=document.activeElement;if(!el||!form.contains(el))return;
  var data={path:location.pathname,form:allForms().indexOf(form),field:fields(form).indexOf(el)};
  try{if(isTexty(el)&&el.type!=='number'){data.start=el.selectionStart;data.end=el.selectionEnd}}catch(e){}
  try{sessionStorage.setItem(KEY,JSON.stringify(data))}catch(e){}
}
function restoreFocus(){
  var raw;try{raw=sessionStorage.getItem(KEY);sessionStorage.removeItem(KEY)}catch(e){return}
  if(!raw)return;var d;try{d=JSON.parse(raw)}catch(e){return}
  if(d.path!==location.pathname)return;
  var form=allForms()[d.form];if(!form)return;var el=fields(form)[d.field];if(!el)return;
  try{el.focus({preventScroll:true})}catch(e){el.focus()}
  if(typeof d.start==='number'){try{var n=el.value.length;el.setSelectionRange(Math.min(d.start,n),Math.min(d.end,n))}catch(e){}}
}

var RANGES=[['from','to'],['date_from','date_to']];
function dateText(hidden){var w=hidden&&hidden.closest('.date-control');return w?w.querySelector('input[type="text"]'):hidden}
function clearRangeMsg(form){RANGES.forEach(function(r){r.forEach(function(n){var t=dateText(form.elements[n]);if(t&&t._rangeMsg){t.setCustomValidity('');t._rangeMsg=false}})})}
/* the server rejects From > To, and a Custom period without both dates: wait instead of sending it */
function rangeOk(form){
  clearRangeMsg(form);
  for(var i=0;i<RANGES.length;i++){
    var a=form.elements[RANGES[i][0]],b=form.elements[RANGES[i][1]];if(!a||!b)continue;
    if(a.value&&b.value&&a.value>b.value){
      var t=dateText(form._lastDate===a?a:b)||dateText(a);
      if(t){t.setCustomValidity('From date must be on or before To date');t._rangeMsg=true;t.reportValidity()}
      return false;
    }
  }
  var p=periodSelect(form);
  if(p&&p.value==='custom'){var f=form.elements.from,to=form.elements.to;if(f&&to&&(!f.value||!to.value))return false}
  return true;
}
function ready(form){
  var need=form.dataset.autoRequire;
  if(need){var f=form.elements[need];if(!f||!f.value)return false}
  if(!rangeOk(form))return false;
  return form.checkValidity();
}
function submit(form){
  clearTimeout(form._autoTimer);
  if(form.dataset.autoSubmitting||!ready(form))return;
  form.dataset.autoSubmitting='1';
  rememberFocus(form);
  form.classList.add('is-loading');
  if(form.requestSubmit)form.requestSubmit();else form.submit();
  /* a submit handler may cancel; allow another try */
  setTimeout(function(){delete form.dataset.autoSubmitting;form.classList.remove('is-loading')},1500);
}
function later(form,ms){clearTimeout(form._autoTimer);form._autoTimer=setTimeout(function(){submit(form)},ms)}

function dateTextOk(hidden){
  var w=hidden.closest('.date-control');if(!w)return true;
  var t=w.querySelector('input[type="text"]');
  return !t||!t.value.trim()||!!hidden.value;
}
function periodSelect(form){return form.querySelector('select[name="period"]')}
function isRangeDate(el){return el.name==='from'||el.name==='to'}
function setDate(hidden,iso){
  hidden.value=iso;hidden._lastVal=iso;
  var t=dateText(hidden);if(t&&t!==hidden){t.value=window.KaanixDate?window.KaanixDate.toDisplay(iso):iso;t.setCustomValidity('')}
}
/* same rules as the Dashboard: one date picked -> use it for both ends; reversed -> swap */
function completeRange(form){
  var f=form.elements.from,t=form.elements.to;if(!f||!t)return;
  var a=f.value||t.value,b=t.value||f.value;if(!a)return;
  if(a>b){var x=a;a=b;b=x}
  if(f.value!==a)setDate(f,a);
  if(t.value!==b)setDate(t,b);
}
/* preset ranges: mirrors _period() in analytics_web.py (used only to fill / recognise dates) */
function iso(d){return d.getFullYear()+'-'+('0'+(d.getMonth()+1)).slice(-2)+'-'+('0'+d.getDate()).slice(-2)}
function presets(){
  var t=new Date();t.setHours(0,0,0,0);
  var add=function(n){var d=new Date(t);d.setDate(d.getDate()+n);return d};
  var monday=add(-((t.getDay()+6)%7));
  var lmEnd=new Date(t.getFullYear(),t.getMonth(),0),lmStart=new Date(lmEnd.getFullYear(),lmEnd.getMonth(),1);
  var T=iso(t);
  return [['today',T,T],['yesterday',iso(add(-1)),iso(add(-1))],['last7',iso(add(-6)),T],['week',iso(monday),T],
          ['month',iso(new Date(t.getFullYear(),t.getMonth(),1)),T],['last_month',iso(lmStart),iso(lmEnd)],
          ['year',iso(new Date(t.getFullYear(),0,1)),T]];
}
function presetRange(key){var p=presets();for(var i=0;i<p.length;i++)if(p[i][0]===key)return p[i];return null}
function presetFor(a,b,select){
  var p=presets();for(var i=0;i<p.length;i++){
    if(p[i][1]===a&&p[i][2]===b&&select.querySelector('option[value="'+p[i][0]+'"]'))return p[i][0];
  }
  return 'custom';
}

function wire(form){
  /* pages with their own live search (e.g. Customers) only need the button hidden */
  if(form.dataset.liveSearch&&form.dataset.autoFilter!=='off'){hideButtons(form);return}
  if(form.dataset.autoFilterWired||!managed(form))return;
  form.dataset.autoFilterWired='1';
  hideButtons(form);
  form.querySelectorAll('.date-control input[type="hidden"]').forEach(function(h){h._lastVal=h.value});

  form.addEventListener('input',function(e){
    var el=e.target;if(!el.name||el.dataset.autoFilter==='skip')return;
    if(el.closest('.date-control')&&el.type==='hidden'){            /* date picker (see date-input.js) */
      if(!dateTextOk(el))return;
      /* date-input.js re-fires input on every submit; only react to a real change */
      if(el.value===el._lastVal)return;
      el._lastVal=el.value;
      form._lastDate=el;
      var p=periodSelect(form);
      if(p&&isRangeDate(el)&&el.value){
        completeRange(form);
        /* 27 -> 27 when today is 27 is "Today", not "Custom Range" (same for other presets) */
        p.value=presetFor(form.elements.from.value,form.elements.to.value,p);
      }
      later(form,PICK_DELAY);return;
    }
    if(isTexty(el))later(form,TYPE_DELAY);
  });

  form.addEventListener('change',function(e){
    var el=e.target;if(!el.name||el.dataset.autoFilter==='skip')return;
    if(isTexty(el)||(el.type==='hidden'&&el.closest('.date-control')))return; /* handled on input */
    if(el.type==='checkbox'){var d=el.closest('details');if(d&&d.open){form._pendingDetails=d;return}}
    if(el.name==='period'&&el.value==='custom'){                   /* wait for the dates */
      var first=form.querySelector('.date-control input[type="text"]');if(first)first.focus();return;
    }
    if(el.name==='period'){                                        /* preset period: show its dates right away */
      var r=presetRange(el.value),f=form.elements.from,t=form.elements.to;
      if(f&&t&&f.closest('.date-control')&&t.closest('.date-control')){setDate(f,r?r[1]:'');setDate(t,r?r[2]:'')}
    }
    later(form,PICK_DELAY);
  });

  /* multi-select dropdowns apply when they close, not on every tick */
  form.querySelectorAll('details').forEach(function(d){
    d.addEventListener('toggle',function(){if(!d.open&&form._pendingDetails===d){form._pendingDetails=null;later(form,PICK_DELAY)}});
  });

  form.addEventListener('keydown',function(e){
    if(e.key!=='Enter'||e.target.tagName==='TEXTAREA'||e.target.tagName==='BUTTON')return;
    if(e.target.dataset.autoFilter==='skip')return;
    e.preventDefault();submit(form);
  });
}

function init(){allForms().forEach(wire);restoreFocus()}
/* run after date-input.js has wrapped the date fields (it also waits for DOMContentLoaded) */
if(document.readyState==='complete')init();else document.addEventListener('DOMContentLoaded',init);
})();
