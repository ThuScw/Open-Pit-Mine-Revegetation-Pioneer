from pathlib import Path
import json,csv,datetime as dt,shutil,sys
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.patches import Rectangle,FancyArrowPatch,Polygon
from matplotlib import font_manager
from PIL import Image

O=Path(__file__).resolve().parents[1];A=O/'assets';S=O/'sources'
font_manager.fontManager.addfont('C:/Windows/Fonts/msyh.ttc')
plt.rcParams.update({'font.family':'Microsoft YaHei','font.size':10,'axes.unicode_minus':False,'svg.fonttype':'none','pdf.fonttype':42,'axes.spines.top':False,'axes.spines.right':False,'axes.labelcolor':'#222222','text.color':'#222222','xtick.color':'#555555','ytick.color':'#555555','axes.edgecolor':'#7A848C','savefig.facecolor':'white'})
BLUE='#285F82';GREEN='#36877D';GOLD='#C58A39';GRAY='#7A848C';PALE='#EFF4F4';INK='#222222'
manifest=[]
def save(fig,name,basis):
 fig.savefig(A/(name+'.png'),dpi=320,bbox_inches='tight',pad_inches=.12)
 fig.savefig(A/(name+'.svg'),bbox_inches='tight',pad_inches=.12)
 plt.close(fig);manifest.append({'file':name+'.png','source':basis,'editable':name+'.svg'})
def canvas(w=6.8,h=3.8):
 fig,ax=plt.subplots(figsize=(w,h));ax.set(xlim=(0,100),ylim=(0,100));ax.axis('off');return fig,ax
def box(ax,x,y,w,h,title,sub='',color=BLUE,fs=10):
 ax.add_patch(Rectangle((x,y),w,h,facecolor='white',edgecolor=color,lw=1.1))
 ax.text(x+w/2,y+h*.65 if sub else y+h/2,title,ha='center',va='center',fontsize=fs,color=color,fontweight='bold')
 if sub:ax.text(x+w/2,y+h*.26,sub,ha='center',va='center',fontsize=fs-1,linespacing=1.5)
def arrow(ax,a,b,color=GRAY):ax.add_patch(FancyArrowPatch(a,b,arrowstyle='-|>',mutation_scale=11,lw=1,color=color))

# 01. Policy milestones, chronological order and exact publication dates.
fig,ax=canvas(6.8,3.5)
ys=[86,65,44,23];dates=['2005.08.15','2018.09.28','2026.06—09','2026.10']
heads=['“两山”理念提出','西露天矿综合治理视察','国家“十五五”生态部署','辽宁规划与修复项目进展']
descs=['生态价值与发展方向','科学评估论证与整合利用','生态系统多样性、稳定性、持续性','西露天矿综合治理与北帮西区项目']
ax.plot([21,21],[21,87],color=GRAY,lw=1.1)
for y,d,t,s in zip(ys,dates,heads,descs):
 ax.scatter([21],[y],s=45,color=GREEN,zorder=3);ax.text(17,y,d,ha='right',va='center',fontsize=10)
 ax.text(26,y+3,t,fontsize=11,fontweight='bold',color=BLUE);ax.text(26,y-5,s,fontsize=9.6)
save(fig,'01_policy','正文1.1；国家发展改革委与辽宁省政府官网，文献[1—5]。国家规划通知落款2026-06-21，网页发布2026-09-28。')

# 02. Real image with analyst-defined observation grid, projected coordinates.
geo=json.loads((S/'map_geometry.json').read_text(encoding='utf-8'));b=geo['bounds_utm']
bg=Image.open(S/'mine_truecolour.png')
fig,ax=plt.subplots(figsize=(6.8,3.85));ax.imshow(bg,extent=[b[0],b[2],b[1],b[3]],origin='upper')
for c in geo['cells']:
 xy=np.array(c.get('utm',c.get('polygon_utm',[])))
 if xy.size==0:
  # Existing map geometry stores projected vertices under projected.
  key=next((k for k,v in c.items() if isinstance(v,list) and len(v)>=4 and isinstance(v[0],list) and v[0][0]>1000),None)
  if key is None:raise ValueError(list(c.keys()))
  xy=np.array(c[key])
 ax.plot(xy[:,0],xy[:,1],color='white',lw=1.3)
 ax.text(xy[:-1,0].mean(),xy[:-1,1].mean(),c['id'],ha='center',va='center',fontsize=10,color='white',bbox={'facecolor':'#182725','alpha':.75,'edgecolor':'none','pad':3})
ax.set_xlabel('UTM 51N 东向坐标 / m');ax.set_ylabel('北向坐标 / m');ax.ticklabel_format(style='plain',useOffset=False)
ax.tick_params(labelsize=8);ax.set_xticks([570000,572000,574000,576000]);ax.set_yticks([4631500,4632500,4633500,4634500]);ax.set_aspect('equal')
x=b[0]+400;y=b[1]+250;ax.plot([x,x+1000],[y,y],color='white',lw=3);ax.text(x+500,y+90,'1 km',ha='center',color='white',fontsize=9)
ax.annotate('N',xy=(b[2]-260,b[3]-450),xytext=(b[2]-260,b[3]-950),ha='center',color='white',arrowprops={'arrowstyle':'-|>','color':'white'})
save(fig,'02_area','Sentinel-2真彩色纹理：S2B_51TWG_20250711_1_L2A；map_geometry.json的UTM51N边界及G1—G6研究网格。')

# 03. Units are conceptual, not invented field boundaries.
fig,ax=canvas(6.8,3.1)
for i,(t,s) in enumerate([('矿区场景','西露天矿'),('修复工程','范围与目标'),('管理地块','阶段与植被'),('卫星像元','20 m观测'),('现场样方','覆盖与标签')]):
 x=1+i*20;box(ax,x,47,18,31,t,s,BLUE if i<3 else GREEN,9)
 if i<4:arrow(ax,(x+18,62),(x+20,62))
ax.text(49,28,'地块编号 + 边界版本 + 观测时间',ha='center',fontsize=11,color=GREEN)
ax.text(49,12,'空间叠置与样本聚合构成共同分析单位',ha='center',fontsize=10)
save(fig,'03_units','正文2.2分析单元设计；20m为当前归档裁剪栅格；图为尺度关联示意。')

# 04. Distinct input, analysis and field loop.
fig,ax=canvas(6.8,4.5)
items=[('地块建档','边界 · 目标 · 工程阶段'),('资料汇集','卫星 · 台账 · 现场样本'),('观测质控','反射率 · 掩膜 · 有效比例'),('恢复状态分析','同季节背景 · AI模型'),('生成核查清单','异常任务 / 资料补采'),('现场核查','样方 · 航片 · 原因复核'),('管护与复查','措施 · 时间 · 证据编号'),('阶段成效评估','变化 · 持续性 · 工作收益')]
coords=[(3,76),(54,76),(54,54),(3,54),(3,32),(54,32),(54,10),(3,10)]
for i,((t,s),(x,y)) in enumerate(zip(items,coords)):box(ax,x,y,42,17,f'{i+1:02d}  {t}',s,BLUE if i<4 else GREEN,10)
for a,b2 in [((45,84.5),(54,84.5)),((75,76),(75,71)),((54,62.5),(45,62.5)),((24,54),(24,49)),((45,40.5),(54,40.5)),((75,32),(75,27)),((54,18.5),(45,18.5))]:arrow(ax,a,b2)
save(fig,'04_route','正文2.3及方法章节；本研究总体方法与业务流程。')

obs=list(csv.DictReader((S/'observations.csv').open(encoding='utf-8-sig')))
metrics=json.loads((S/'metrics.json').read_text(encoding='utf-8'))
pred=list(csv.DictReader((S/'predictions.csv').open(encoding='utf-8-sig')))
# 05. Actual counts, consistent denominator.
fig,axes=plt.subplots(1,2,figsize=(6.8,3.15),gridspec_kw={'width_ratios':[.9,1.35]})
years=range(2021,2026);counts=[len({r['scene_id'] for r in obs if r['date'].startswith(str(y))}) for y in years]
axes[0].bar([str(y) for y in years],counts,color=BLUE,width=.6);axes[0].set_ylabel('归档影像 / 景');axes[0].set_ylim(0,25)
for i,n in enumerate(counts):axes[0].text(i,n+.5,str(n),ha='center',fontsize=9)
groups=['G1','G2','G3','G4','G5','G6'];good=[sum(r['cell_id']==g and bool(r['ndvi']) for r in obs) for g in groups]
axes[1].barh(groups,good,color=GREEN,label='有效NDVI');axes[1].barh(groups,82-np.array(good),left=good,color='#E2E6E7',label='其余观测')
for i,n in enumerate(good):axes[1].text(n+1,i,str(n),va='center',fontsize=9)
axes[1].invert_yaxis();axes[1].set_xlabel('各观测区记录数 / 条');axes[1].legend(frameon=False,ncol=2,fontsize=8,loc='upper center',bbox_to_anchor=(.5,-.17))
for a,label in zip(axes,['a','b']):a.text(-.16,1.04,label,transform=a.transAxes,fontweight='bold',fontsize=11)
fig.tight_layout(w_pad=2);save(fig,'05_availability','observations.csv去重场景及有效NDVI计数；492条记录，199条有效。')

# 06. Observed points; connecting lines only for short within-year gaps.
fig,axes=plt.subplots(2,1,figsize=(6.8,4.0),sharex=True)
for ax,g,col in zip(axes,['G1','G2'],[GREEN,BLUE]):
 rr=sorted([r for r in obs if r['cell_id']==g and r['ndvi']],key=lambda r:r['date']);x=[dt.datetime.fromisoformat(r['date']) for r in rr];y=[float(r['ndvi']) for r in rr]
 for i in range(len(x)-1):
  if (x[i+1]-x[i]).days<=45:ax.plot(x[i:i+2],y[i:i+2],color=col,lw=.7,alpha=.6)
 ax.scatter(x,y,color=col,s=13,zorder=3);ax.set_ylim(0,.9);ax.set_ylabel('NDVI');ax.text(.015,.88,g,transform=ax.transAxes,fontweight='bold',color=col);ax.grid(axis='y',lw=.4,alpha=.25)
axes[-1].xaxis.set_major_locator(mdates.YearLocator());axes[-1].xaxis.set_major_formatter(mdates.DateFormatter('%Y'));axes[-1].set_xlabel('观测日期');fig.tight_layout(h_pad=.5)
save(fig,'06_series','observations.csv中G1、G2的有效NDVI；点为逐景中位数，45天以内相邻观测以细线连接。')

# 07. Model roles with explicit development stage labels, not defensive prose.
fig,ax=canvas(6.8,4.0)
for x,t,s in [(1,'遥感序列','指标 · 质量 · 日期'),(35,'工程与物候','类型 · 恢复年龄 · 阶段'),(69,'现场样本','覆盖测量 · 核查标签')]:
 box(ax,x,78,30,20,t,s,GRAY,9.5);arrow(ax,(x+15,78),(x+15,69))
box(ax,1,52,98,17,'地块关联与特征组织','边界版本 · 资料截止时间 · 独立标签',BLUE,10)
for x,t,s in [(1,'背景与时序预测','同期背景 / Chronos-2'),(35,'覆盖度回归研究','光谱特征 / 参考覆盖度'),(69,'恢复状态分类研究','物候 / 工程 / 观测特征')]:
 arrow(ax,(x+15,52),(x+15,43));box(ax,x,23,30,20,t,s,BLUE,9.5);arrow(ax,(x+15,23),(x+15,14))
box(ax,1,0,98,14,'地块证据卡 → 现场核查 → 管护复查与评估','',GREEN,10)
save(fig,'07_ai','正文4—5章；背景规则和预测为现有实现及历史实验，覆盖回归与状态分类为现场标签驱动的研究方法。')

# 08. Schematic validation protocol, not fabricated sample allocation.
fig,ax=canvas(6.8,3.25)
ax.text(26,91,'建模期',ha='center',fontweight='bold');ax.text(54,91,'验证期',ha='center',fontweight='bold');ax.text(83,91,'未来测试期',ha='center',fontweight='bold')
for y,title,vals in [(64,'开发地块',['训练模型','选择阈值','时间外推测试']),(35,'留出地块',['整块保留','整块保留','时空联合测试'])]:
 ax.text(1,y+8,title,fontsize=10)
 for x,t,c in zip([15,43,72],vals,[BLUE,GOLD,GREEN]):box(ax,x,y,25,20,t,'',c,9.5)
ax.text(50,12,'地块与相邻工程分区成组；目标窗口之间设置时间间隔',ha='center',fontsize=10)
save(fig,'08_validation','正文5.3实验设计；示意独立训练、验证与测试关系，样本数量由现场调查确定。')

# 09. Recompute metrics from the 2025 evaluated targets.
names={'recent':'最近有效值','harmonic':'季节谐波','chronos2':'Chronos-2'};methods=['recent','harmonic','chronos2']
fig,axes=plt.subplots(1,2,figsize=(6.8,3.25),sharey=True)
for ax,h,label in zip(axes,[15,30],['a  第1窗口（0—15天）','b  第2窗口（15—30天）']):
 vals=[]
 for method in methods:
  rr=[r for r in pred if r['origin'].startswith('2025') and int(r['horizon_days'])==h and r['method']==method and r['actual']]
  mae=np.mean([abs(float(r['prediction'])-float(r['actual'])) for r in rr]);record=next(m for m in metrics if m['year']=='2025' and m['horizon_days']==h and m['method']==method);assert abs(mae-record['mae'])<1e-10;assert len(rr)==14;vals.append(mae)
 ax.bar([names[m] for m in methods],vals,color=[GRAY,BLUE,GREEN],width=.57)
 for i,n in enumerate(vals):ax.text(i,n+.002,f'{n:.4f}',ha='center',fontsize=9)
 ax.set_ylim(0,.112);ax.text(.0,1.04,label,transform=ax.transAxes,fontsize=10);ax.tick_params(axis='x',labelsize=9)
axes[0].set_ylabel('MAE / NDVI');fig.tight_layout(w_pad=2)
save(fig,'09_errors','predictions.csv逐条重算2025年MAE，与metrics.json相符；每窗口n=14，8个起报日期，G1与G2。')

# 10. Pre-registered illustrative origin, window-based intervals and truth.
origin='2025-07-24';start=dt.datetime.fromisoformat(origin)
fig,axes=plt.subplots(2,1,figsize=(6.8,4.05),sharex=True)
for ax,g in zip(axes,['G1','G2']):
 rr=[r for r in obs if r['cell_id']==g and r['ndvi'] and '2025-05-20'<=r['date']<origin]
 ax.scatter([dt.datetime.fromisoformat(r['date']) for r in rr],[float(r['ndvi']) for r in rr],s=18,c=GRAY,label='起报前有效观测')
 for j,r in enumerate(sorted([r for r in pred if r['cell_id']==g and r['origin']==origin and r['method']=='chronos2'],key=lambda r:int(r['horizon_days']))):
  left=mdates.date2num(dt.datetime.fromisoformat(r['target_start']));right=mdates.date2num(dt.datetime.fromisoformat(r['target_end']));lo=float(r['q10']);hi=float(r['q90']);mid=float(r['prediction'])
  ax.add_patch(Rectangle((left,lo),right-left,hi-lo,facecolor=GREEN,alpha=.2,edgecolor='none',label='10%—90%分位区间' if j==0 else None));ax.plot([left,right],[mid,mid],color=GREEN,lw=1.7,label='预测中位数' if j==0 else None)
  if r['actual']:ax.scatter([(left+right)/2],[float(r['actual'])],marker='D',c=GOLD,s=28,label='窗口观测目标' if j==0 else None,zorder=4)
 ax.axvline(start,ls='--',c=BLUE,lw=.8);ax.text(.015,.88,g,transform=ax.transAxes,fontweight='bold');ax.set_ylabel('NDVI');ax.set_ylim(0,.95);ax.grid(axis='y',alpha=.2,lw=.4)
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
handles=[Line2D([],[],marker='o',ls='',color=GRAY,label='起报前有效观测'),Line2D([],[],color=GREEN,lw=1.7,label='预测中位数'),Patch(facecolor=GREEN,alpha=.2,label='10%—90%分位区间'),Line2D([],[],marker='D',ls='',color=GOLD,label='窗口观测目标')]
axes[0].legend(handles=handles,loc='upper left',bbox_to_anchor=(0,1.42),ncol=2,frameon=False,fontsize=8.4)
axes[-1].xaxis.set_major_locator(mdates.DayLocator(interval=15));axes[-1].xaxis.set_major_formatter(mdates.DateFormatter('%m-%d'));axes[-1].set_xlabel('2025年日期');fig.tight_layout(h_pad=.4)
save(fig,'10_forecast','2025-07-24既有案例起报；predictions.csv的原生15天窗口与观测目标，模型为Chronos-2。')

(O/'reports/figure_sources.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'figures':len(manifest),'output':str(A)},ensure_ascii=True))
