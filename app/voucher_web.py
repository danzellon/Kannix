"""Tenant-scoped vouchers with atomic, branch-aware redemption."""
import secrets
from datetime import date, datetime, time, timezone, timedelta
from zoneinfo import ZoneInfo
from io import BytesIO
from flask import abort, g, flash, jsonify, redirect, render_template, request, url_for, Response
from sqlalchemy import case, func, or_, select, update
from barcode import Code128
from barcode.writer import SVGWriter
from .models import Branch, InventoryAudit, MasterProjection, SecurityAudit, Voucher, VoucherType, now_utc
from .admin_web import DEFAULTS
from .barcode_allocator import allocate_barcode

def register_voucher_routes(app, db, login_required, branch_ids, page_result, has_permission):
 def allowed(right):
  if not has_permission(g.web_user,right): abort(403)
 def audit(action,v,details=None):
  db().add(InventoryAudit(company_id=g.web_user.company_id,branch_id=v.branch_id,user_id=g.web_user.id,action=action,entity_type='VOUCHER',entity_global_id=v.voucher_number,details=details or {},created_at_utc=now_utc()));db().add(SecurityAudit(company_id=g.web_user.company_id,branch_id=v.branch_id,user_id=g.web_user.id,username=g.web_user.username,action=action,module='VOUCHER',entity_type='VOUCHER',entity_reference=v.batch_reference or v.voucher_number,details=details or {},created_at_utc=now_utc()))
 def activity(action,reference,branch_id,details=None,entity_type='VOUCHER_BATCH'):
  db().add(SecurityAudit(company_id=g.web_user.company_id,branch_id=branch_id,user_id=g.web_user.id,username=g.web_user.username,action=action,module='VOUCHER',entity_type=entity_type,entity_reference=reference,details=details or {},created_at_utc=now_utc()))
 def batch_filter(batch_key):
  return (Voucher.company_id==g.web_user.company_id,or_(Voucher.batch_reference==batch_key,Voucher.voucher_number==batch_key))
 def scoped(i):
  v=db().get(Voucher,i)
  if not v or v.company_id!=g.web_user.company_id: abort(404)
  return v
 def expired(v):
  value=v.expires_at_utc
  if value and value.tzinfo is None:value=value.replace(tzinfo=timezone.utc)
  return bool(value and value<=now_utc())
 def company_zone():
  business=dict(DEFAULTS['business']);business.update(((g.get('company_settings').business if g.get('company_settings') else {}) or {}))
  try:return ZoneInfo(business.get('timezone') or 'UTC')
  except Exception:return timezone.utc
 def expiry_utc(raw):
  day=date.fromisoformat(raw)
  return datetime.combine(day,time.max,tzinfo=company_zone()).astimezone(timezone.utc)
 def default_expiry(days):
  return (now_utc().astimezone(company_zone()).date()+timedelta(days=days)).isoformat()
 @app.route('/vouchers/types',methods=['GET','POST'])
 @login_required
 def voucher_types():
  allowed('vouchers.manage_types')
  if request.method=='POST':
   name=request.form.get('name','').strip()[:120]
   if not name: abort(422)
   row=VoucherType(company_id=g.web_user.company_id,name=name,description=request.form.get('description','')[:1000],validity_days=max(1,min(request.form.get('validity_days',30,type=int) or 30,3650)),default_value=request.form.get('value',0),one_time_use=True,is_active=True);db().add(row);db().flush();activity('VOUCHER_TYPE_CREATED',row.name,None,{'name':row.name,'default_value':str(row.default_value)},'VOUCHER_TYPE');db().commit();flash('Voucher type created.','success');return redirect(url_for('voucher_types'))
  f=[VoucherType.company_id==g.web_user.company_id];q=request.args.get('q','').strip()[:120]
  if q:f.append(VoucherType.name.ilike('%'+q+'%'))
  result=page_result(db(),select(VoucherType).where(*f).order_by(VoucherType.name,VoucherType.id),select(func.count()).select_from(VoucherType).where(*f))
  return render_template('voucher_types.html',rows=result['rows'],result=result)
 @app.post('/vouchers/types/<int:type_id>')
 @login_required
 def voucher_type_edit(type_id):
  allowed('vouchers.manage_types');row=db().get(VoucherType,type_id)
  if not row or row.company_id!=g.web_user.company_id:abort(404)
  name=request.form.get('name','').strip()[:120]
  if not name:abort(422,'Voucher type name required')
  old=row.name;row.name=name;row.description=request.form.get('description','')[:1000];row.validity_days=max(1,min(request.form.get('validity_days',30,type=int) or 30,3650));row.default_value=request.form.get('value',0);activity('VOUCHER_TYPE_EDITED',row.name,None,{'old_name':old,'name':row.name,'default_value':str(row.default_value)},'VOUCHER_TYPE');db().commit();return redirect(url_for('voucher_types'))
 @app.post('/vouchers/types/<int:type_id>/toggle')
 @login_required
 def voucher_type_toggle(type_id):
  allowed('vouchers.manage_types');row=db().get(VoucherType,type_id)
  if not row or row.company_id!=g.web_user.company_id:abort(404)
  row.is_active=not row.is_active;activity('VOUCHER_TYPE_REACTIVATED' if row.is_active else 'VOUCHER_TYPE_ARCHIVED',row.name,None,{'active':row.is_active},'VOUCHER_TYPE');db().commit();return redirect(url_for('voucher_types'))
 @app.route('/vouchers/issue',methods=['GET','POST'])
 @login_required
 def voucher_issue():
  allowed('vouchers.issue');bs=db().scalars(select(Branch).where(Branch.company_id==g.web_user.company_id,Branch.id.in_(branch_ids(g.web_user)),Branch.is_active.is_(True)).order_by(Branch.name)).all();types=db().scalars(select(VoucherType).where(VoucherType.company_id==g.web_user.company_id,VoucherType.is_active.is_(True)).order_by(VoucherType.name)).all()
  values={key:request.form.get(key,request.args.get(key,'')) for key in ('customer_global_id','voucher_type_id','branch_id','quantity','value','notes','expiry_date','issuance_mode','recipient_mode')}
  if request.method=='GET':
   selected_customer=db().scalar(select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.global_id==values['customer_global_id'],MasterProjection.entity_type=='CUSTOMER',MasterProjection.is_active.is_(True))) if values['customer_global_id'] else None
   return render_template('voucher_issue.html',branches=bs,types=types,values=values,error=None,selected_customer=selected_customer,default_expiries={t.id:default_expiry(t.validity_days) for t in types})
  customer=db().scalar(select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.global_id==values['customer_global_id'],MasterProjection.entity_type=='CUSTOMER',MasterProjection.is_active.is_(True)));typ=db().get(VoucherType,request.form.get('voucher_type_id',type=int));bid=request.form.get('branch_id',type=int);raw_qty=request.form.get('quantity',type=int);qty=raw_qty or 0
  try:value=float(values['value']) if values['value'].strip() else float(typ.default_value if typ else 0)
  except ValueError:value=-1
  try:expires=expiry_utc(values['expiry_date'] or default_expiry(typ.validity_days if typ else 1))
  except ValueError:expires=None
  mode=(values['issuance_mode'] or 'INDIVIDUAL').upper();recipient_mode=(values['recipient_mode'] or 'CUSTOMER').upper();names=request.form.getlist('recipient_name');mobiles=request.form.getlist('recipient_mobile');emails=request.form.getlist('recipient_email');ages=request.form.getlist('recipient_age');countries=request.form.getlist('recipient_country');passports=request.form.getlist('recipient_passport')
  if mode not in {'INDIVIDUAL','GROUP'}:mode='INDIVIDUAL'
  if mode=='GROUP' and recipient_mode=='INDIVIDUAL' and (len(names)!=qty or any(not x.strip() for x in names)):
   return render_template('voucher_issue.html',branches=bs,types=types,values=values,error='Enter a name for every voucher recipient.',selected_customer=customer,default_expiries={t.id:default_expiry(t.validity_days) for t in types}),422
  if not customer or not typ or typ.company_id!=g.web_user.company_id or bid not in {b.id for b in bs} or qty<1 or qty>100 or value<0 or not expires:
   return render_template('voucher_issue.html',branches=bs,types=types,values=values,error='Select a valid customer, voucher type, expiry date, permitted branch, quantity (1–100), and voucher value.',selected_customer=customer,default_expiries={t.id:default_expiry(t.validity_days) for t in types}),422
  start=now_utc();created=[];batch_reference='VB-'+datetime.now(timezone.utc).strftime('%Y%m%d')+'-'+secrets.token_hex(6).upper()
  for index in range(qty):
   token=secrets.token_hex(10).upper();number='KV-'+datetime.now(timezone.utc).strftime('%Y%m%d')+'-'+token[:12];barcode=allocate_barcode(db(),g.web_user.company_id,'voucher');recipient={'name':customer.name}
   if mode=='GROUP' and recipient_mode=='INDIVIDUAL':recipient={'name':names[index].strip()[:160],'mobile':(mobiles[index] if index<len(mobiles) else '')[:50],'email':(emails[index] if index<len(emails) else '')[:160],'age':(ages[index] if index<len(ages) else '')[:20],'country':(countries[index] if index<len(countries) else '')[:100],'passport':(passports[index] if index<len(passports) else '')[:100]}
   v=Voucher(company_id=g.web_user.company_id,voucher_type_id=typ.id,customer_global_id=customer.global_id,branch_id=bid,voucher_number=number,barcode=barcode,batch_reference=batch_reference,issuance_mode=mode,recipient_details=recipient,status='ISSUED',valid_from_utc=start,expires_at_utc=expires,notes=values['notes'][:1000],value=value,issued_by_user_id=g.web_user.id);db().add(v);created.append(v)
  db().flush()
  activity('VOUCHER_BATCH_ISSUED',f'{customer.name} — {typ.name} — {qty} voucher'+('s' if qty!=1 else ''),bid,{'customer':customer.name,'voucher_type':typ.name,'mode':mode.title(),'quantity':qty,'rate':value,'total':value*qty,'batch_reference':batch_reference})
  db().commit();return render_template('voucher_issued.html',vouchers=created,customer=customer,voucher_type=typ)
 @app.get('/vouchers/customer-search')
 @login_required
 def voucher_customer_search():
  allowed('vouchers.issue');q=request.args.get('q','').strip()[:100]
  if len(q)<2:return jsonify({'items':[]})
  # Customers are company masters.  Issuance validates the same tenant-wide active
  # customer scope, so search must not hide a customer merely because it was created
  # by a different branch of this tenant.
  match='%'+q+'%';rows=db().scalars(select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.entity_type=='CUSTOMER',MasterProjection.is_active.is_(True),or_(MasterProjection.name.ilike(match),MasterProjection.attributes['mobile'].as_string().ilike(match),MasterProjection.attributes['contact'].as_string().ilike(match),MasterProjection.attributes['customer_code'].as_string().ilike(match))).order_by(MasterProjection.name,MasterProjection.id).limit(20)).all()
  items=[]
  for x in rows:
   attrs=x.attributes or {};mobile=attrs.get('mobile',attrs.get('contact',''));code=attrs.get('customer_code','');detail=' | '.join(part for part in (mobile,('Code: '+code) if code else '') if part)
   items.append({'id':x.global_id,'global_id':x.global_id,'name':x.name,'mobile':mobile,'customer_code':code,'detail':detail})
  return jsonify({'items':items})
 @app.get('/vouchers')
 @login_required
 def vouchers_page():
  allowed('vouchers.view');f=[Voucher.company_id==g.web_user.company_id];q=request.args.get('q','').strip()[:120];status=request.args.get('status','');branch=request.args.get('branch_id',type=int);typ=request.args.get('type_id',type=int)
  if q:f.append(or_(Voucher.voucher_number.ilike('%'+q+'%'),Voucher.barcode.ilike('%'+q+'%'),Voucher.customer_global_id.in_(select(MasterProjection.global_id).where(MasterProjection.company_id==g.web_user.company_id,or_(MasterProjection.name.ilike('%'+q+'%'),MasterProjection.attributes['mobile'].as_string().ilike('%'+q+'%'))))))
  if status:f.append(Voucher.status==status)
  if branch:
   if branch not in branch_ids(g.web_user):abort(403)
   f.append(Voucher.branch_id==branch)
  if typ:f.append(Voucher.voucher_type_id==typ)
  for key,column,is_end in (('issue_from',Voucher.created_at_utc,False),('issue_to',Voucher.created_at_utc,True),('expiry_from',Voucher.expires_at_utc,False),('expiry_to',Voucher.expires_at_utc,True)):
   raw=request.args.get(key,'')
   if raw:
    try: point=datetime.fromisoformat(raw).replace(tzinfo=timezone.utc)
    except ValueError: abort(422,'Invalid voucher date filter')
    f.append(column < point+timedelta(days=1) if is_end else column>=point)
  key=func.coalesce(Voucher.batch_reference,Voucher.voucher_number).label('batch_key');grouped=select(key,func.min(Voucher.customer_global_id).label('customer_id'),func.min(Voucher.voucher_type_id).label('type_id'),func.min(Voucher.branch_id).label('branch_id'),func.min(Voucher.issuance_mode).label('mode'),func.count().label('qty'),func.min(Voucher.value).label('rate'),func.min(Voucher.expires_at_utc).label('expiry'),func.max(Voucher.created_at_utc).label('created'),func.sum(case((Voucher.status=='ISSUED',1),else_=0)).label('issued'),func.sum(case((Voucher.status=='REDEEMED',1),else_=0)).label('redeemed'),func.sum(case((Voucher.status=='CANCELLED',1),else_=0)).label('cancelled'),func.sum(case(((Voucher.status=='ISSUED') & (Voucher.expires_at_utc<=now_utc()),1),else_=0)).label('expired')).where(*f).group_by(key).subquery();per_page=request.args.get('per_page',25,type=int);per_page=per_page if per_page in {25,50,100} else 25;total=int(db().scalar(select(func.count()).select_from(grouped)) or 0);pages=max(1,(total+per_page-1)//per_page);page=min(max(1,request.args.get('page',1,type=int)),pages);shown_rows=db().execute(select(grouped).order_by(grouped.c.created.desc(),grouped.c.batch_key.desc()).limit(per_page).offset((page-1)*per_page)).all();rows={'rows':[dict(x._mapping) for x in shown_rows],'total':total,'page':page,'pages':pages,'per_page':per_page,'first':(page-1)*per_page+1 if total else 0,'last':min(page*per_page,total)};counts={s:c for s,c in db().execute(select(Voucher.status,func.count()).where(Voucher.company_id==g.web_user.company_id).group_by(Voucher.status))};counts['VALID_UNUSED']=db().scalar(select(func.count()).select_from(Voucher).where(Voucher.company_id==g.web_user.company_id,Voucher.status=='ISSUED',or_(Voucher.expires_at_utc.is_(None),Voucher.expires_at_utc>now_utc()))) or 0
  shown=rows['rows'];customer_names=dict(db().execute(select(MasterProjection.global_id,MasterProjection.name).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.global_id.in_([v['customer_id'] for v in shown]))).all());type_names=dict(db().execute(select(VoucherType.id,VoucherType.name).where(VoucherType.company_id==g.web_user.company_id)).all())
  return render_template('vouchers.html',result=rows,counts=counts,customer_names=customer_names,type_names=type_names)
 @app.get('/vouchers/batches/<path:batch_key>')
 @login_required
 def voucher_batch_detail(batch_key):
  allowed('vouchers.view');f=batch_filter(batch_key);first=db().scalar(select(Voucher).where(*f).order_by(Voucher.id).limit(1))
  if not first:abort(404)
  result=page_result(db(),select(Voucher).where(*f).order_by(Voucher.id),select(func.count()).select_from(Voucher).where(*f));customer=db().scalar(select(MasterProjection).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.global_id==first.customer_global_id));typ=db().get(VoucherType,first.voucher_type_id);return render_template('voucher_batch_detail.html',vouchers=result['rows'],result=result,customer=customer,typ=typ,batch_key=batch_key)
 @app.get('/vouchers/batches/<path:batch_key>/print')
 @login_required
 def voucher_batch_print(batch_key):
  allowed('vouchers.print');vouchers=db().scalars(select(Voucher).where(Voucher.company_id==g.web_user.company_id,or_(Voucher.batch_reference==batch_key,Voucher.voucher_number==batch_key)).order_by(Voucher.id)).all()
  if not vouchers:abort(404)
  first=vouchers[0];activity('VOUCHER_BATCH_PRINTED',f'{batch_key} — {len(vouchers)} vouchers',first.branch_id,{'quantity':len(vouchers),'batch_reference':batch_key})
  customer_names={v.customer_global_id:(v.recipient_details or {}).get('name') or db().scalar(select(MasterProjection.name).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.global_id==v.customer_global_id)) for v in vouchers};type_names=dict(db().execute(select(VoucherType.id,VoucherType.name).where(VoucherType.company_id==g.web_user.company_id)).all());db().commit();return render_template('voucher_print.html',batch=vouchers,customer_names=customer_names,type_names=type_names)
 @app.post('/vouchers/batches/<path:batch_key>/expiry')
 @login_required
 def voucher_batch_expiry(batch_key):
  allowed('vouchers.issue');items=db().scalars(select(Voucher).where(*batch_filter(batch_key)).order_by(Voucher.id)).all()
  if not items:abort(404)
  try:new_expiry=expiry_utc(request.form.get('expiry_date',''))
  except ValueError:abort(422,'Valid expiry date required')
  eligible=[v for v in items if v.status=='ISSUED'];old=eligible[0].expires_at_utc if eligible else None
  for v in eligible:v.expires_at_utc=new_expiry
  activity('VOUCHER_BATCH_EXPIRY_CHANGED',f'{batch_key} — {len(eligible)} of {len(items)} vouchers',items[0].branch_id,{'updated':len(eligible),'quantity':len(items),'old_expiry':old.isoformat() if old else None,'new_expiry':new_expiry.isoformat()});db().commit();flash(f'Expiry changed for {len(eligible)} of {len(items)} vouchers.','success');return redirect(url_for('vouchers_page'))
 @app.post('/vouchers/batches/<path:batch_key>/cancel')
 @login_required
 def voucher_batch_cancel(batch_key):
  allowed('vouchers.cancel');reason=request.form.get('reason','').strip()[:1000]
  if not reason:abort(422,'Cancellation reason required')
  items=db().scalars(select(Voucher).where(*batch_filter(batch_key)).order_by(Voucher.id)).all()
  if not items:abort(404)
  eligible=[v for v in items if v.status=='ISSUED']
  for v in eligible:v.status='CANCELLED'
  activity('VOUCHER_BATCH_CANCELLED',f'{batch_key} — {len(eligible)} of {len(items)} vouchers cancelled',items[0].branch_id,{'cancelled':len(eligible),'quantity':len(items),'reason':reason});db().commit();flash(f'{len(eligible)} of {len(items)} vouchers cancelled.','success');return redirect(url_for('vouchers_page'))
 @app.route('/vouchers/verify',methods=['GET','POST'])
 @login_required
 def voucher_verify():
  allowed('vouchers.verify');value=request.values.get('barcode','').strip()[:120];v=db().scalar(select(Voucher).where(Voucher.company_id==g.web_user.company_id,or_(Voucher.barcode==value,Voucher.voucher_number==value))) if value else None;state='NOT FOUND' if value and not v else ('EXPIRED' if v and v.status=='ISSUED' and expired(v) else v.status if v else '');branches=db().scalars(select(Branch).where(Branch.company_id==g.web_user.company_id,Branch.id.in_(branch_ids(g.web_user)),Branch.is_active.is_(True)).order_by(Branch.name)).all();customer_name=db().scalar(select(MasterProjection.name).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.global_id==v.customer_global_id)) if v else None;return render_template('voucher_verify.html',voucher=v,state=state,current_user_branches=branches,customer_name=customer_name)
 @app.get('/vouchers/<int:voucher_id>/barcode.svg')
 @login_required
 def voucher_barcode(voucher_id):
  allowed('vouchers.view');v=scoped(voucher_id);out=BytesIO();Code128(v.barcode,writer=SVGWriter()).write(out,{'write_text':False,'module_width':0.28,'module_height':14,'quiet_zone':3});return Response(out.getvalue(),mimetype='image/svg+xml',headers={'Cache-Control':'private, no-store'})
 @app.post('/vouchers/<int:voucher_id>/redeem')
 @login_required
 def voucher_redeem(voucher_id):
  allowed('vouchers.redeem');v=scoped(voucher_id)
  # A voucher belongs to the tenant, not only to its issuing branch.  The redeeming
  # operator must select a branch they are allowed to operate; the original issuing
  # branch remains immutable in ``branch_id``.
  redeeming_branch_id=request.form.get('branch_id',type=int)
  permitted=set(branch_ids(g.web_user))
  if redeeming_branch_id not in permitted:abort(403)
  now=now_utc();r=db().execute(update(Voucher).where(Voucher.id==v.id,Voucher.company_id==g.web_user.company_id,Voucher.status=='ISSUED',or_(Voucher.expires_at_utc.is_(None),Voucher.expires_at_utc>now)).values(status='REDEEMED',redeemed_at_utc=now,redeemed_by_user_id=g.web_user.id,redeemed_branch_id=redeeming_branch_id),execution_options={'synchronize_session':False})
  if r.rowcount!=1:db().rollback();flash('Voucher is already used, expired, or unavailable.','error');return redirect(url_for('voucher_verify',barcode=v.barcode))
  db().flush();audit('VOUCHER_REDEEMED',v,{'redeeming_branch_id':redeeming_branch_id,'redeeming_user_id':g.web_user.id});db().commit();flash('Voucher redeemed.','success');return redirect(url_for('voucher_verify',barcode=v.barcode))
 @app.post('/vouchers/<int:voucher_id>/cancel')
 @login_required
 def voucher_cancel(voucher_id):
  allowed('vouchers.cancel');v=scoped(voucher_id)
  if v.branch_id not in branch_ids(g.web_user):abort(403)
  reason=request.form.get('reason','').strip()[:1000]
  if v.status!='ISSUED' or not reason:
   flash('Only unused vouchers can be cancelled, and a cancellation reason is required.','error');return redirect(url_for('vouchers_page'))
  v.status='CANCELLED';audit('VOUCHER_CANCELLED',v,{'reason':reason});db().commit();return redirect(url_for('vouchers_page'))
 @app.post('/vouchers/<int:voucher_id>/expiry')
 @login_required
 def voucher_expiry_change(voucher_id):
  allowed('vouchers.issue');v=scoped(voucher_id)
  if v.status!='ISSUED':abort(422,'Only unused vouchers can be updated')
  try:new_expiry=expiry_utc(request.form.get('expiry_date',''))
  except ValueError:abort(422,'Valid expiry date required')
  old=v.expires_at_utc;v.expires_at_utc=new_expiry;audit('VOUCHER_EXPIRY_CHANGED',v,{'old_expiry':old.isoformat() if old else None,'new_expiry':new_expiry.isoformat()});db().commit();flash('Voucher expiry updated.','success');return redirect(url_for('vouchers_page'))
 @app.get('/vouchers/<int:voucher_id>/print')
 @login_required
 def voucher_print(voucher_id):
  allowed('vouchers.print');v=scoped(voucher_id);typ=db().get(VoucherType,v.voucher_type_id);customer=db().scalar(select(MasterProjection).where(MasterProjection.company_id==v.company_id,MasterProjection.global_id==v.customer_global_id));audit('VOUCHER_PRINTED',v);db().commit();return render_template('voucher_print.html',voucher=v,typ=typ,customer=customer)
 @app.get('/vouchers/print-batch')
 @login_required
 def voucher_print_batch():
  allowed('vouchers.print');ids=[int(x) for x in request.args.getlist('id') if x.isdigit()][:100];vouchers=db().scalars(select(Voucher).where(Voucher.company_id==g.web_user.company_id,Voucher.id.in_(ids)).order_by(Voucher.id)).all()
  if vouchers:activity('VOUCHER_BATCH_PRINTED',f'Selected batch — {len(vouchers)} vouchers',vouchers[0].branch_id,{'quantity':len(vouchers)})
  customer_names=dict(db().execute(select(MasterProjection.global_id,MasterProjection.name).where(MasterProjection.company_id==g.web_user.company_id,MasterProjection.global_id.in_([v.customer_global_id for v in vouchers]))).all());type_names=dict(db().execute(select(VoucherType.id,VoucherType.name).where(VoucherType.company_id==g.web_user.company_id)).all())
  db().commit();return render_template('voucher_print.html',batch=vouchers,customer_names=customer_names,type_names=type_names)
