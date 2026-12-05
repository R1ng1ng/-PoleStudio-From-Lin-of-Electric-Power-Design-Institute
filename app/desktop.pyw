import os
import sys
import json
import time
import shutil
import subprocess
import traceback
import sqlite3
import msvcrt
import ctypes
import queue
import threading
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog
from settings import APP,CFG,CONFIG,HOME_DIR,load,write_json
from catalog import Catalog,stats,pack,SCHEMA
from holdouts import choose as choose_holdout, members as holdout_members
from jobs import submit,recover,jobdir,checkpoint
from selection import champion
from validation_results import read_comparison
from viewer import Viewer
from folders import INBOX, scan_project

NAV_BG='#10264A'
NAV_HOVER='#1C4172'
NAV_SELECTED='#155AC1'

def apply_theme(root):
    page='#EDF4FC'
    ink='#183454'
    surface='#F8FBFF'
    button_bg='#DCEBFC'
    edge='#A9C3E1'
    muted='#536C85'
    disabled='#E5ECF4'
    root.configure(background=page)
    for widget in ('Text','Listbox'):
        for option,color in [('background',surface),('foreground',ink),('selectBackground',NAV_SELECTED),
                             ('selectForeground','white'),('highlightColor',NAV_SELECTED),('highlightBackground',edge)]:
            root.option_add(f'*{widget}.{option}',color)
    root.option_add('*Toplevel.background',page)

    style=ttk.Style(root);style.theme_use('clam')
    style.configure('.',font=('Microsoft YaHei UI',10),background=page,foreground=ink,
                    bordercolor=edge,lightcolor=surface,darkcolor=edge,focuscolor=NAV_SELECTED,
                    fieldbackground=surface,selectbackground=NAV_SELECTED,selectforeground='white',
                    troughcolor='#DFEAF7')
    style.configure('Title.TLabel',font=('Microsoft YaHei UI',14,'bold'))
    style.configure('TButton',padding=(9,5),background=button_bg)
    style.map('TButton',background=[('disabled',disabled),('pressed','#ACCDF2'),('active','#C6DFFB')],
              foreground=[('disabled',muted)],bordercolor=[('focus',NAV_SELECTED),('active','#729CD0')])
    style.configure('Accent.TButton',background=NAV_SELECTED,foreground='white',
                    lightcolor=NAV_SELECTED,darkcolor=NAV_SELECTED,bordercolor='#124FA8',focuscolor='white')
    style.map('Accent.TButton',background=[('disabled',disabled),('pressed','#103D80'),('active','#194E9C')],
              foreground=[('disabled',muted)])
    style.configure('Treeview',rowheight=29,background=surface,fieldbackground=surface)
    style.map('Treeview',background=[('selected',NAV_SELECTED)],foreground=[('selected','white')])
    style.configure('Treeview.Heading',font=('Microsoft YaHei UI',10,'bold'),background=button_bg)
    style.map('Treeview.Heading',background=[('active','#C6DFFB')])
    for name in ('TEntry','TCombobox','TSpinbox'):
        style.configure(name,background=button_bg,fieldbackground=surface,arrowcolor=ink)
        style.map(name,fieldbackground=[('disabled',disabled),('readonly',surface)],
                  foreground=[('disabled',muted)],bordercolor=[('focus',NAV_SELECTED)])
    style.map('TCheckbutton',background=[('active',button_bg)],indicatorbackground=[('selected','#B5D6FF')])
    style.configure('TScrollbar',background='#C2D7EF',arrowcolor=ink)
    style.map('TScrollbar',background=[('pressed','#88AFDD'),('active','#A5C5EA')])

def button(bar,text,cmd,accent=False):
    w=ttk.Button(bar,text=text,command=cmd,style='Accent.TButton' if accent else 'TButton')
    w.pack(side='left',padx=(0,6),pady=3)
    return w
def tree(parent,columns,heights=14):
    box=ttk.Frame(parent);box.pack(fill='both',expand=True,pady=5)
    tv=ttk.Treeview(box,columns=[k for k,w in columns],show='headings',height=heights,selectmode='extended')
    for k,w in columns:tv.heading(k,text=k);tv.column(k,width=w,minwidth=36,stretch=True)
    scroll=ttk.Scrollbar(box,command=tv.yview);tv.configure(yscrollcommand=scroll.set)
    scroll.pack(side='right',fill='y');tv.pack(fill='both',expand=True)
    return tv
def setrows(tv,records):
    sel=tv.selection()
    tv.delete(*tv.get_children())
    for i,values in records:tv.insert('','end',iid=str(i),values=values)
    tv.selection_set([i for i in sel if tv.exists(i)])
def stamp(t):return time.strftime('%m-%d %H:%M',time.localtime(t))
def focus_existing():
    import psutil
    api=ctypes.windll.user32
    def visit(hwnd,_):
        if not api.IsWindowVisible(hwnd):return True
        title=ctypes.create_unicode_buffer(256)
        api.GetWindowTextW(hwnd,title,256)
        if title.value!='杆位工作台 · Pole Studio':return True
        pid=ctypes.c_ulong()
        api.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
        try:
            process=psutil.Process(pid.value)
            if not any(Path(a).name=='desktop.pyw' for a in process.cmdline()):return True
            data=Path(process.environ().get('POLE_STUDIO_DATA',APP/'工作数据')).resolve()
            if data!=HOME_DIR:return True
        except (psutil.Error,OSError):return True
        api.ShowWindow(hwnd,9);api.SetForegroundWindow(hwnd)
        return False
    api.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool,ctypes.c_void_p,ctypes.c_void_p)(visit),0)

def pathask(kind,title):
    return filedialog.askopenfilename(title=title,filetypes=[(title,kind),('全部文件','*.*')])
def form(parent,title,fields):
    top=tk.Toplevel(parent);top.title(title);top.transient(parent);top.resizable(False,False)
    area=ttk.Frame(top,padding=18);area.pack();entries={}
    for n,(key,label,val,kind) in enumerate(fields):
        ttk.Label(area,text=label).grid(row=n,column=0,padx=(0,12),pady=5,sticky='w')
        if kind is bool:
            var=tk.BooleanVar(value=val);w=ttk.Checkbutton(area,variable=var)
        else:
            var=tk.StringVar(value=val)
            w=ttk.Combobox(area,textvariable=var,values=kind,state='readonly',width=35) if isinstance(kind,list) else ttk.Entry(area,textvariable=var,width=38)
        entries[key]=var;w.grid(row=n,column=1,sticky='ew')
    chosen=[]
    def ok():
        chosen.append({k:v.get() for k,v in entries.items()});top.destroy()
    buttons=ttk.Frame(area);buttons.grid(row=len(fields),columnspan=2,sticky='e',pady=(12,0))
    button(buttons,'取消',top.destroy);button(buttons,'确定',ok,True)
    top.grab_set();parent.wait_window(top)
    return chosen[0] if chosen else None

class Studio(tk.Tk):
    def __init__(self):
        super().__init__()
        self.lock=(HOME_DIR/'窗口.lock').open('a+b')
        self.lock.seek(0)
        try:msvcrt.locking(self.lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            self.lock.close();self.destroy()
            focus_existing()
            raise SystemExit(0)
        self.title('杆位工作台 · Pole Studio');self.geometry('1270x790');self.minsize(970,630)
        self.iconbitmap(default=str(APP/'pole-studio.ico'))
        self.db=Catalog();self.db.seed();recover(self.db);self.jobs_seen=set()
        self.report_callback_exception=self.on_error
        apply_theme(self)
        side=tk.Frame(self,bg=NAV_BG,width=165);side.pack(side='left',fill='y');side.pack_propagate(False)
        self.sidebar=side;self.review_focused=False
        tk.Label(side,text='杆位工作台',font=('Microsoft YaHei UI',19,'bold'),bg=NAV_BG,fg='white').pack(pady=(23,22))
        self.main=ttk.Frame(self,padding=(16,12));self.main.pack(side='right',fill='both',expand=True)
        self.titlevar=tk.StringVar()
        self.heading=ttk.Label(self.main,textvariable=self.titlevar,font=('Microsoft YaHei UI',18,'bold'))
        self.heading.pack(anchor='w',pady=(0,10))
        self.pages={};self.buttons={}
        for name in ['项目与图幅','影像复核','训练与模型','任务记录','设置与备份']:
            self.pages[name]=ttk.Frame(self.main)
            b=tk.Button(side,text=name,anchor='w',padx=23,pady=9,bd=0,font=('Microsoft YaHei UI',11),
                bg=NAV_BG,fg='white',activebackground=NAV_HOVER,activeforeground='white',command=lambda n=name:self.show(n))
            b.bind('<Enter>',lambda e,n=name:e.widget.configure(bg=NAV_SELECTED if self.page==n else NAV_HOVER))
            b.bind('<Leave>',lambda e,n=name:e.widget.configure(bg=NAV_SELECTED if self.page==n else NAV_BG))
            b.pack(fill='x');self.buttons[name]=b
        self.project=tk.StringVar();self.model=tk.StringVar();self.limit=tk.StringVar(value='0.15')
        self.optional=tk.StringVar(value='仅主模型');self.epochs=tk.IntVar(value=6);self.smoke=tk.BooleanVar()
        self.quick=tk.StringVar();self.jobinfo=tk.StringVar()
        INBOX.mkdir(parents=True,exist_ok=True)
        self.folder_busy=False;self.folder_timer=None;self.folder_report=''
        self.folder_status=tk.StringVar()
        self.setup_images();self.viewer=Viewer(self.pages['影像复核'],self);self.viewer.pack(fill='both',expand=True)
        self.setup_models();self.setup_jobs();self.setup_settings()
        self.bind('<Control-z>',lambda e:self.viewer.history(-1) if self.page=='影像复核' else None)
        self.bind('<Control-y>',lambda e:self.viewer.history(1) if self.page=='影像复核' else None)
        self.bind('<Escape>',self.escape_review)
        self.refresh();self.show('项目与图幅')
        self.poll_timer=self.after(1000,self.poll)
        self.folder_timer=self.after_idle(self.scan_inbox)
        self.protocol('WM_DELETE_WINDOW',self.close)
    def close(self):
        self.viewer.yellow.finish()
        if self.folder_timer:self.after_cancel(self.folder_timer)
        self.after_cancel(self.poll_timer);self.viewer.after_cancel(self.viewer.timer)
        if self.viewer.pending:self.viewer.after_cancel(self.viewer.pending)
        self.viewer.thread.requests.put(None)
        self.lock.close()
        self.db.db.close();self.destroy()
    def on_error(self,typ,val,tb):
        with (HOME_DIR/'界面错误.log').open('a',encoding='utf8') as f: traceback.print_exception(typ,val,tb,file=f)
        messagebox.showerror('操作提示',str(val),parent=self)
    def escape_review(self,event):
        if self.page!='影像复核':return
        pen=self.viewer.yellow
        if pen.path:
            pen.cancel()
            self.viewer.info.set('已取消正在绘制的黄线。')
        elif self.review_focused:self.set_review_focus(False)
        elif pen.enabled.get():
            pen.enabled.set(False)
            pen.toggle()
        else:self.viewer.cancel_move()
    def set_review_focus(self,enabled):
        if self.page!='影像复核' or self.review_focused==enabled:return
        v=self.viewer
        width,height=v.cv.winfo_width(),v.cv.winfo_height()
        origin=v.origin
        fitted=v.fit_mode
        self.review_focused=enabled
        if enabled:
            self.sidebar.pack_forget();self.heading.pack_forget();self.main.configure(padding=0)
            v.toolbar.grid_remove();v.status_label.grid_remove();v.details.pack_forget()
        else:
            self.sidebar.pack(side='left',fill='y',before=self.main)
            self.heading.pack(anchor='w',pady=(0,10),before=self.pages[self.page])
            self.main.configure(padding=(16,12))
            v.toolbar.grid();v.status_label.grid();v.details.pack(side='right',fill='y')
        self.update_idletasks()
        if fitted=='project':v.fit_project()
        elif fitted=='tile':v.fit()
        elif v.r:
            v.origin=(origin[0]+(v.cv.winfo_width()-width)/2,origin[1]+(v.cv.winfo_height()-height)/2)
            v.redraw()
        v.cv.focus_set()
    def show(self,name):
        if getattr(self,'page',None)=='影像复核' and name!='影像复核':self.viewer.yellow.finish()
        if self.review_focused and name!='影像复核':self.set_review_focus(False)
        for key,page in self.pages.items():
            page.pack_forget();self.buttons[key].config(bg=NAV_SELECTED if name==key else NAV_BG,
                                                       activebackground=NAV_SELECTED if name==key else NAV_HOVER)
        self.pages[name].pack(fill='both',expand=True);self.page=name
        self.titlevar.set(name if name!='影像复核' or not self.viewer.i else '影像复核   /   '+Path(self.db.image(self.viewer.i)['path']).name)
        if name=='任务记录':self.refresh_jobs()
        if name in ('项目与图幅','训练与模型'):self.refresh()
    def setup_images(self):
        area=self.pages['项目与图幅'];bar=ttk.Frame(area);bar.pack(fill='x')
        self.pc=ttk.Combobox(bar,textvariable=self.project,state='readonly',width=22);self.pc.pack(side='left',padx=(0,8));self.pc.bind('<<ComboboxSelected>>',lambda e:self.refresh())
        button(bar,'新建项目',self.new_project);button(bar,'导入 TIFF',self.add_images);button(bar,'工程参照图',self.set_template)
        folders=ttk.Frame(area);folders.pack(fill='x')
        button(folders,'导入台区文件夹',self.pick_project_folder,True)
        button(folders,'打开台区目录',lambda:os.startfile(INBOX))
        button(folders,'刷新台区目录',self.scan_inbox)
        self.folder_label=ttk.Label(folders,textvariable=self.folder_status,cursor='hand2')
        self.folder_label.pack(side='left',padx=5)
        self.folder_label.bind('<Button-1>',lambda e:self.show_folder_report())
        ttk.Label(area,textvariable=self.quick).pack(anchor='w',pady=(8,0))
        self.tiles=tree(area,[('图幅',120),('审核状态',120),('当前有效点',90),('审核版本',70),('文件位置',365)])
        self.tiles.bind('<Double-1>',lambda e:self.open_view())
        controls=ttk.Frame(area);controls.pack(fill='x',pady=4)
        ttk.Label(controls,text='主模型').pack(side='left')
        self.mc=ttk.Combobox(controls,textvariable=self.model,width=23,state='readonly');self.mc.pack(side='left',padx=5)
        self.mc.bind('<<ComboboxSelected>>',lambda event:self.apply_model_threshold())
        ttk.Label(controls,text='对照').pack(side='left')
        self.mc2=ttk.Combobox(controls,textvariable=self.optional,width=18,state='readonly');self.mc2.pack(side='left',padx=5)
        ttk.Label(controls,text='最低置信度').pack(side='left');ttk.Entry(controls,textvariable=self.limit,width=6).pack(side='left')
        actions=ttk.Frame(area);actions.pack(fill='x')
        button(actions,'识别所选图幅',self.predict,True);button(actions,'进入影像复核',self.open_view)
        button(actions,'导入 CAD 复核',self.cad_import);button(actions,'导出 DWG / DXF / CSV',self.cad_export)
        button(actions,'审核版本',self.versions)
    def setup_models(self):
        area=self.pages['训练与模型']
        self.default_label=ttk.Label(area,style='Title.TLabel');self.default_label.pack(anchor='w')
        filters=ttk.Frame(area);filters.pack(fill='x',pady=3)
        ttk.Label(filters,text='验证范围').pack(side='left')
        self.score_scope=ttk.Combobox(filters,width=34,state='readonly');self.score_scope.pack(side='left',padx=5)
        ttk.Label(filters,text='比较阈值').pack(side='left')
        self.score_threshold=ttk.Combobox(filters,width=6,state='readonly');self.score_threshold.pack(side='left',padx=5)
        for control in (self.score_scope,self.score_threshold):
            control.bind('<<ComboboxSelected>>',lambda event:self.refresh_validation())
        button(filters,'所选模型逐项目明细',self.project_detail)
        self.val_label=ttk.Label(area);self.val_label.pack(anchor='w',pady=3)
        self.models=tree(area,[('模型',225),('参考杆',52),('圈对',50),('需补画',55),('需删除',55),('精确率',60),('召回率',60),('最低召回台区',145),('F1',46),('误差/m',52),('推理/s',52),('创建时间',82)],6)
        self.models.bind('<Double-1>',lambda event:self.project_detail())
        bar=ttk.Frame(area);bar.pack(fill='x')
        button(bar,'设为默认模型',self.set_default);button(bar,'添加本地权重',self.add_model);button(bar,'评估所选模型',self.evaluate_model);button(bar,'模型来源 / 文件',self.model_details)
        button(bar,'独立验证图像区',self.show_holdouts)
        button(bar,'多图选模结果',self.open_selection_report)
        ttk.Separator(area).pack(fill='x',pady=7)
        ttk.Label(area,text='选择已审核图幅进行微调',style='Title.TLabel').pack(anchor='w')
        self.training=tree(area,[('工程 / 图幅',200),('审核版本',65),('有效杆位',75),('状态',100)],5)
        bar=ttk.Frame(area);bar.pack(fill='x')
        ttk.Label(bar,text='轮数').pack(side='left');ttk.Spinbox(bar,from_=1,to=500,textvariable=self.epochs,width=4).pack(side='left',padx=5)
        ttk.Checkbutton(bar,text='小样本冒烟测试',variable=self.smoke,command=lambda:self.epochs.set(1 if self.smoke.get() else 6)).pack(side='left')
        button(bar,'开始训练',self.train,True)
        button(bar,'仅历史数据',lambda:self.train(history_only=True))
        button(bar,'数据清单',self.inventory)
        self.auto_parent=tk.BooleanVar(value=not self.fixed_parent())
        ttk.Checkbutton(bar,text='自动选择训练起点',variable=self.auto_parent,command=self.toggle_auto_parent).pack(side='left')
        self.parent_hint=ttk.Label(area)
        self.parent_hint.pack(anchor='w')
    def setup_jobs(self):
        area=self.pages['任务记录']
        self.jobs=tree(area,[('任务',165),('类型',80),('状态',75),('启动时间',92),('消息',260)],6)
        self.jobs.bind('<<TreeviewSelect>>',lambda e:self.log())
        bar=ttk.Frame(area);bar.pack(fill='x')
        button(bar,'打开任务目录',self.open_job);button(bar,'另存 CAD 成果',self.save_cad);button(bar,'检查点后停止',self.stop);button(bar,'恢复训练',self.resume);button(bar,'预览 CAD 差异',self.apply_cad)
        ttk.Label(area,textvariable=self.jobinfo).pack(anchor='w',pady=4)
        self.logs=tk.Text(area,height=12,font=('Consolas',10),bg='#112640',fg='#DFEEFF',wrap='word',state='disabled');self.logs.pack(fill='both',expand=True)
    def setup_settings(self):
        area=self.pages['设置与备份']
        ttk.Label(area,text='本机运行环境',style='Title.TLabel').pack(anchor='w')
        self.paths={}
        for key,title,pattern in [('core','AutoCAD 核心控制台','*.exe'),('python','训练解释器','python.exe'),
                                  ('val','固定验证影像','*.tif'),('truth','固定验证参考点','*.csv'),('test','预留独立测试影像','*.tif'),('test_truth','独立测试参考点','*.csv')]:
            line=ttk.Frame(area);line.pack(fill='x',pady=4)
            ttk.Label(line,text=title,width=17).pack(side='left')
            v=tk.StringVar(value=CFG.get(key,''));self.paths[key]=v;ttk.Entry(line,textvariable=v).pack(side='left',fill='x',expand=True)
            def browse(v=v,p=pattern,t=title):
                path=pathask(p,t)
                if path:v.set(path)
            button(line,'选择',browse)
        bar=ttk.Frame(area);bar.pack(anchor='w',pady=8)
        button(bar,'保存设置',self.save_cfg,True);button(bar,'备份工作库',self.backup)
        button(bar,'恢复工作库',self.restore)
        button(bar,'打开数据目录',lambda:os.startfile(HOME_DIR));button(bar,'使用说明',lambda:os.startfile(APP/'使用说明.txt'))
        button(bar,'独立验收',self.self_test)
        ttk.Label(area,text='数据库保存点位、审核版本及模型索引。影像、权重、后台任务按原路径单独保管。').pack(anchor='w',pady=8)
    def save_cfg(self):
        new=dict(CFG)
        for key,v in self.paths.items():
            value=v.get().strip()
            if (value or key=='python') and not Path(value).is_file():raise ValueError('文件不存在：'+value)
            new[key]=value
        if bool(new["val"])!=bool(new["truth"]):raise ValueError("请同时选择固定验证影像和参考点。")
        write_json(CONFIG,new);CFG.update(new);messagebox.showinfo('设置','设置已保存，将用于新任务。')
    def backup(self):
        self.viewer.yellow.finish()
        target=self.db.backup()
        shutil.copy2(CONFIG,target.with_suffix('.settings.json'))
        messagebox.showinfo('备份完成',str(target)+'\n同目录已保存本机配置副本。')
    def self_test(self):
        if self.db.one("select id from job where state in ('排队','运行中')"):raise ValueError('请在当前任务结束后运行验收')
        if messagebox.askyesno('独立验收','将用合成影像验证默认权重的识别、审核、训练和评估，结果保存在临时目录，完成时会显示路径。继续？'):
            subprocess.Popen([CFG['python'],str(APP/'selfcheck.py')],cwd=APP)
    def restore(self):
        if self.folder_busy:raise ValueError('请在台区文件夹导入结束后恢复工作库')
        f=pathask('*.sqlite','选择工作库备份')
        if not f:return
        if self.db.one("select id from job where state in ('排队','运行中')"):raise ValueError('请在后台任务结束后恢复')
        if Path(f).resolve()==self.db.path:raise ValueError('请选择备份文件')
        src=sqlite3.connect(Path(f).resolve().as_uri()+'?mode=ro',uri=True)
        try:
            if src.execute('pragma integrity_check').fetchone()[0]!='ok' or src.execute('pragma user_version').fetchone()[0]!=1:
                raise ValueError('备份损坏或版本不兼容')
            required={'project','tile','edit','review','job','pref','model'}
            if not required.issubset({r[0] for r in src.execute("select name from sqlite_master where type='table'")}):raise ValueError('无效的项目数据库')
            if not messagebox.askyesno('恢复备份','将先备份当前工作库，再恢复选定版本。继续？'):return
            self.viewer.yellow.finish()
            saved=self.db.backup();src.backup(self.db.db);self.db.db.executescript(SCHEMA)
        finally:src.close()
        self.viewer.reset();self.jobs_seen.clear()
        self.model.set('');recover(self.db);self.show('项目与图幅')
        messagebox.showinfo('恢复完成','恢复前备份已保存至 '+str(saved))
    def inventory(self):
        lines=['本次选择的审核图幅（历史样本来自本工作库已完成的训练）']
        for i in self.training.selection():
            t=self.db.image(int(i));lines.append(f"{t['path']}　V{t['version']}")
        top=tk.Toplevel(self);top.title('训练数据来源');text=tk.Text(top,width=105,height=26,wrap='word')
        text.pack(fill='both',expand=True);text.insert('end','\n'.join(lines));text.config(state='disabled')
    def show_holdouts(self):
        top=tk.Toplevel(self);top.title('独立验证图像区');top.geometry('930x600')
        area=ttk.Frame(top,padding=12);area.pack(fill='both',expand=True)
        pool=holdout_members(self.db)
        ttk.Label(area,text=f'累计留出 {len(pool)} 幅',style='Title.TLabel').pack(anchor='w')
        tv=tree(area,[('项目',165),('图幅',100),('冻结审核版本',100),('留出任务',220)],5)
        setrows(tv,[(r['tile'],(r['project'],Path(r['path']).name,r['version'],r['job'])) for r in pool])
        reports={}
        for job in self.db.query("select id from job where kind in ('训练','恢复','评估') order by created desc"):
            path=jobdir(job['id'])/'独立验证/report.json'
            if path.is_file():reports[job['id']]=path
        bar=ttk.Frame(area);bar.pack(fill='x')
        ttk.Label(bar,text='验证记录').pack(side='left')
        selected=tk.StringVar(value=next(iter(reports),''))
        runs=ttk.Combobox(bar,state='readonly',values=list(reports),textvariable=selected,width=32)
        runs.pack(side='left',padx=5)
        threshold=tk.StringVar(value='0.50')
        ttk.Label(bar,text='置信度').pack(side='left')
        levels=ttk.Combobox(bar,state='readonly',values=['0.50','0.15'],textvariable=threshold,width=6)
        levels.pack(side='left',padx=5)
        label=ttk.Label(area);label.pack(anchor='w',pady=4)
        results=tree(area,[('项目 / 图幅',180),('人工杆数',70),('预测圈数',70),('圈对',55),('漏检',55),('误检',55),('精确率',70),('召回率',70)],7)
        def display(event=None):
            if not selected.get():
                label.config(text='暂无验证报告。可在「评估所选模型」中选择「独立验证图像区」。');return
            report=load(reports[selected.get()]);key=str(float(threshold.get()))
            model=self.db.one('select name from model where path=?',report['weights'])
            label.config(text=f"模型　{model['name'] if model else report['weights']}　｜　报告包含 {len(report['tiles'])} 幅　｜　容差 2 米")
            entries=[('合计',report['totals'][key])]
            entries.extend((r['project']+' / '+Path(r['path']).stem,r['metrics'][key]) for r in report['tiles'])
            setrows(results,[(i,(name,m['references'],m['candidates'],m['tp'],m['fn'],m['fp'],
                        f"{m['precision']:.1%}",f"{m['recall']:.1%}")) for i,(name,m) in enumerate(entries)])
        runs.bind('<<ComboboxSelected>>',display);levels.bind('<<ComboboxSelected>>',display);display()
    def evaluate_model(self):
        sel=self.models.selection()
        if len(sel)!=1:raise ValueError('请选择一个待验证模型')
        options=(['独立验证图像区'] if holdout_members(self.db) else [])+['固定验证']
        if CFG.get('test') and CFG.get('test_truth'):options.append('独立测试')
        chosen=form(self,'模型评估',[('split','数据用途',options[0],options)])
        if not chosen:return
        if chosen['split']=='独立验证图像区':
            return self.launch('评估',dict(weights=sel[0],split=chosen['split']))
        independent=chosen['split']=='独立测试'
        if independent and not messagebox.askyesno('独立测试','确认该图幅从未用于所选权重的训练或调参，并开始最终测试？'):return
        return self.launch('评估',dict(weights=sel[0],split=chosen['split'],val=CFG['test' if independent else 'val'],truth=CFG['test_truth' if independent else 'truth']))
    def refresh(self):
        projects=self.db.query('select * from project order by id')
        self.pmap={r['name']:r for r in projects}
        self.pc['values']=list(self.pmap)
        if self.project.get() not in self.pmap:self.project.set(next(iter(self.pmap),''))
        pr=self.pmap.get(self.project.get(),{'id':-1})
        tiles=self.db.query('select * from tile where project=? order by path',pr['id'])
        def num(r):return sum(not p['rejected'] for p in json.loads(r['points']))
        reserved={r['tile'] for r in holdout_members(self.db)}
        setrows(self.tiles,[(r['id'],(Path(r['path']).name,r['state']+(' · 独立验证' if r['id'] in reserved else ''),num(r),r['version'],r['path'])) for r in tiles])
        self.refresh_review_navigation()
        self.quick.set(f"{len(tiles)} 幅影像　 ·　 {sum(r['state'] in ('已完成审核','已纳入训练') for r in tiles)} 幅已审核")
        models=self.db.query('select * from model order by created')
        self.mmap={r['name']:r['path'] for r in models};default=self.db.default()
        title=next((r['name'] for r in models if r['path']==default),default)
        previous=getattr(self,'_last_default_pair',None)
        choice=self.db.one("select value from pref where key='recall_winner'")
        self.review_winner=json.loads(choice['value']) if choice else {}
        cutoff=self.model_threshold(default)
        pair=(title,cutoff)
        self.default_label.config(text=f'当前默认模型　{title}　｜　识别阈值 {cutoff:.2f}')
        if self.auto_parent.get():
            try:best=champion(self.db)
            except OSError:best=None
            basis=(f"留出 {best['tiles']} 幅合计" if best and best.get('report') else '固定图')
            hint=(f"下轮训练起点　{best['name']}　｜　{basis}　阈值 {best.get('threshold',.5):.2f}　圈对 {best['tp']}、漏掉 {best['fn']}、圈错 {best['fp']}"
                  if best else '当前没有可比的验证成绩，请先评估一个正式模型。')
        elif self.fixed_parent():
            pinned=self.fixed_parent()
            hint='下轮训练起点　'+next((r['name'] for r in models if r['path']==pinned),pinned)+'　（已固定）'
        else:hint='手动训练起点：选中上方模型；未选时使用默认识别模型。'
        self.parent_hint.config(text=hint)
        self.mc['values']=list(self.mmap);self.mc2['values']=['仅主模型',*self.mmap]
        if self.model.get() not in self.mmap or (previous and pair!=previous and self.model.get()==previous[0]):
            self.model.set(title)
            self.apply_model_threshold()
        self._last_default_pair=pair
        self.refresh_validation()
        eligible=self.db.query("select t.*,p.name as project_name from tile t join project p on t.project=p.id where state in ('已完成审核','已纳入训练') order by t.path")
        setrows(self.training,[(r['id'],(r['project_name']+' / '+Path(r['path']).stem,r['version'],num(r),r['state'])) for r in eligible if r['id'] not in reserved])
    def refresh_validation(self):
        fixed='历史固定图'
        aggregate='全部留出项目合计'
        path=self.review_winner.get('report')
        report=read_comparison(path) if path and Path(path).is_file() else {}
        self.validation_report=report
        pool=report.get('pool',[])
        projects=sorted({r['project'] for r in pool})
        project_views={'台区 · '+p:p for p in projects}
        views=([aggregate,*project_views] if report else [])+[fixed]
        self.score_scope['values']=views
        if self.score_scope.get() not in views or (report and not getattr(self,'_had_comparison',False)):
            self.score_scope.set(views[0])
        self._had_comparison=bool(report)
        scope=self.score_scope.get()
        historical=scope==fixed
        levels=['0.15'] if historical else sorted({f"{r['threshold']:.2f}" for r in report['results']})
        self.score_threshold['values']=levels
        if self.score_threshold.get() not in levels:
            self.score_threshold.set(levels[0] if historical else f"{report['winner']['threshold']:.2f}")
        threshold=float(self.score_threshold.get())
        self.score_threshold.config(state='disabled' if historical else 'readonly')
        selected_project=project_views.get(scope)
        if historical:
            label=f"历史对照　{Path(CFG['val']).parent.name} / {Path(CFG['val']).stem}　｜　2 米一对一匹配"
            if not CFG['val']:label='可在设置中指定固定验证图；各次留出验证结果请在任务目录中查看。'
            scores={}
        else:
            tiles=[t for t in pool if not selected_project or t['project']==selected_project]
            records=report['results'] if not selected_project else [r for r in report['projects'] if r['project']==selected_project]
            scores={r['weights']:r for r in records if r['threshold']==threshold}
            label=f"选模验证　{len(set(t['project'] for t in tiles))} 个项目 / {len(tiles)} 幅　｜　2 米一对一匹配　｜　批次 {Path(path).parents[1].name}"
        self.val_label.config(text=label)
        cols=['模型','参考杆','圈对','需补画','需删除','精确率','召回率']
        if historical:cols+=['F1','误差/m','推理/s','创建时间']
        elif scope==aggregate and len(projects)>1:cols.append('最低召回台区')
        self.models.config(displaycolumns=cols)
        default=self.db.default()
        data=[]
        for row in self.db.query('select * from model order by created'):
            weights=row['path']
            if historical:
                m=json.loads(row['metrics'])
                if Path(m.get('validation',''))!=Path(CFG['val']):m={}
            else:m=scores.get(weights,{})
            ref=m['tp']+m['fn'] if 'tp' in m else '—'
            worst='—'
            if '最低召回台区' in cols:
                choices=[r for r in report['projects'] if r['weights']==weights and r['threshold']==threshold and r['references']]
                if choices:
                    low=min(choices,key=lambda r:(r['recall'],r['project']))
                    worst=f"{low['project']} {low['recall']:.1%}"
            name=('● ' if weights==default else '')+row['name']
            if not m and not historical:name+='（未参评）'
            values=[name,ref,*[m.get(k,'—') for k in ('tp','fn','fp')]]
            values.extend('—' if m.get(k) is None else f"{m[k]:.1%}" for k in ('precision','recall'))
            values.append(worst)
            values.extend('—' if m.get(k) is None else f"{m[k]:.3f}" for k in ('f1','mean_err_m','seconds'))
            data.append((weights,[*values,stamp(row['created'])]))
        if not historical:data.sort(key=lambda pair:(pair[0]!=default,pair[0] not in scores))
        setrows(self.models,data)

    def project_detail(self):
        selection=self.models.selection()
        if len(selection)!=1:raise ValueError('请选择一个模型查看逐项目成绩。')
        threshold=float(self.score_threshold.get())
        rows=[r for r in self.validation_report.get('projects',[]) if r['weights']==selection[0] and r['threshold']==threshold]
        if not rows:raise ValueError('该模型尚无这批留出图的逐项目成绩。')
        top=tk.Toplevel(self);top.title('逐项目验证成绩')
        name=self.db.one('select name from model where path=?',selection[0])['name']
        ttk.Label(top,text=f'{name}　｜　留出图　阈值 {threshold:.2f}').pack(anchor='w',padx=6)
        grid=tree(top,[('项目',225),('图幅',48),('参考杆',54),('圈对',54),('需补画',60),('需删除',60),('精确率',62),('召回率',62)],min(10,len(rows)+1))
        setrows(grid,[(i,[r['project'],r['tiles'],r['references'],r['tp'],r['fn'],r['fp'],
                          *['—' if r[k] is None else f'{r[k]:.1%}' for k in ('precision','recall')]])
                      for i,r in enumerate(sorted(rows,key=lambda r:r['project']))])

    def new_project(self):
        name=simpledialog.askstring('新建项目','项目名称',parent=self)
        if name and name.strip():
            with self.db.db:self.db.db.execute("insert into project(name,template) values(?,'')",(name.strip(),))
            self.project.set(name.strip());self.refresh()
    def pick_project_folder(self):
        if self.folder_busy:return
        path=filedialog.askdirectory(title='选择一个台区文件夹（含影像及其坐标文件）',mustexist=True)
        if path:self.import_folders([Path(path)],select=True)
    def scan_inbox(self):
        if self.folder_busy:return
        folders=sorted(p for p in INBOX.iterdir() if p.is_dir() and not p.is_symlink() and not p.is_junction())
        if folders:self.import_folders(folders,select=False)
        else:self.folder_status.set('可将台区文件夹复制到台区目录')
    def import_folders(self,folders,select):
        if self.folder_busy:return
        self.folder_busy=True;self.folder_report='';self.folder_status.set('正在读取影像地理信息…')
        results=queue.Queue()
        library=self.db.path
        def work():
            reports=[]
            errors=[]
            db=None
            try:
                db=Catalog(library)
                for folder in folders:
                    try:reports.append(scan_project(db,folder))
                    except Exception as exc:errors.append(f'{folder}　{exc}')
            except Exception as exc:errors.append(str(exc))
            finally:
                if db:db.db.close()
                results.put((reports,errors))
        def finish():
            if results.empty():
                self.folder_timer=self.after(100,finish);return
            reports,errors=results.get()
            self.folder_timer=None;self.folder_busy=False
            lines=[]
            for report in reports:
                lines.extend([report.summary(),*report.messages])
            self.folder_report='\n'.join(lines+errors)
            registered=[r for r in reports if r.added or r.existing]
            new=[r for r in reports if r.added]
            if select and registered:self.project.set(registered[0].name)
            elif len(new)==1:self.project.set(new[0].name)
            self.refresh()
            issues=len(errors)+sum(len(r.messages) for r in reports)
            self.folder_status.set(f'新增 {sum(r.added for r in reports)} 幅 · '+(f'{issues} 条提示 · ' if issues else '')+'查看明细')
        threading.Thread(target=work,daemon=True).start()
        self.folder_timer=self.after(100,finish)
    def show_folder_report(self):
        if not self.folder_report:return
        top=tk.Toplevel(self);top.title('文件夹导入明细')
        view=tk.Text(top,width=80,height=16,wrap='word')
        view.pack(fill='both',expand=True);view.insert('1.0',self.folder_report);view.config(state='disabled')
    def add_images(self):
        if self.project.get() not in self.pmap:raise ValueError('请先新建项目或导入台区文件夹。')
        from imagery import Raster
        paths=filedialog.askopenfilenames(filetypes=[('正射影像','*.tif *.tiff')])
        with self.db.db:
            for path in paths:
                with Raster(path):pass
                self.db.db.execute('insert or ignore into tile(project,path) values(?,?)',(self.pmap[self.project.get()]['id'],str(Path(path).resolve())))
        self.refresh()
    def set_template(self):
        if self.project.get() not in self.pmap:raise ValueError('请先新建或选择项目。')
        path=pathask('*.dwg *.dxf','选择包含原始影像参照的工程图')
        if path:
            with self.db.db:self.db.db.execute('update project set template=? where id=?',(path,self.pmap[self.project.get()]['id']))
            self.refresh()
    def selected_tiles(self):
        ids=[int(i) for i in self.tiles.selection()]
        if not ids:raise ValueError('请先选择图幅')
        return [self.db.image(i) for i in ids]
    def single(self):
        arr=self.selected_tiles()
        if len(arr)!=1:raise ValueError('此操作请选择一个图幅')
        return arr[0]
    def open_view(self):
        self.open_review_tile(self.single())
    def open_review_tile(self,row):
        self.show('影像复核');self.update_idletasks();self.viewer.open(row['id']);self.titlevar.set('影像复核   /   '+Path(row['path']).name)
        selected=str(row['id'])
        if not self.tiles.exists(selected):
            project=self.db.one('select p.name from project p join tile t on t.project=p.id where t.id=?',row['id'])
            self.project.set(project['name']);self.refresh()
        self.tiles.selection_set(selected);self.tiles.focus(selected);self.tiles.see(selected)
        self.refresh_review_navigation()
    def refresh_review_navigation(self):
        viewer=self.viewer
        ids=[r['id'] for r in self.db.query(
            'select id from tile where project=(select project from tile where id=?) order by path',viewer.i)]
        index=ids.index(viewer.i) if ids else 0
        viewer.previous_button.state(['!disabled' if index>0 else 'disabled'])
        viewer.next_button.state(['!disabled' if index+1<len(ids) else 'disabled'])
        self.previous_review_id=ids[index-1] if index>0 else None
        self.next_review_id=ids[index+1] if index+1<len(ids) else None
    def browse_review(self,forward):
        target=self.next_review_id if forward else self.previous_review_id
        if target is not None:self.open_review_tile(self.db.image(target))
    def continue_review(self,tile):
        current=self.db.image(tile)
        project=self.db.one('select name from project where id=?',current['project'])['name']
        self.project.set(project)
        self.refresh()
        # Use the same path order as the project list, wrapping once at its end.
        following=self.db.one("""select id,path from tile where project=?
            and state not in ('已完成审核','已纳入训练')
            order by (path <= ?),path limit 1""",current['project'],current['path'])
        if following:
            self.open_review_tile(following)
        else:
            self.viewer.info.set(f'「{project}」本项目已审完。')
        selected=str(self.viewer.i)
        self.tiles.selection_set(selected)
        self.tiles.focus(selected)
        self.tiles.see(selected)
    def launch(self,kind,cfg):
        key=submit(self.db,kind,cfg);self.jobs_seen.add(key);self.show('任务记录')
        self.jobs.selection_set(key);self.log();return key
    def fixed_parent(self):
        row=self.db.one("select value from pref where key='fixed_parent'")
        return row['value'] if row else None
    def toggle_auto_parent(self):
        if self.auto_parent.get():
            with self.db.db:self.db.db.execute("delete from pref where key='fixed_parent'")
        self.refresh()
    def model_threshold(self,weights):
        if weights==self.fixed_parent():return .15
        winner=self.review_winner
        return winner['threshold'] if winner and weights==winner['weights'] else .15
    def apply_model_threshold(self):
        threshold=self.model_threshold(self.mmap.get(self.model.get()))
        self.limit.set(f'{threshold:.2f}')
    def open_selection_report(self):
        best=self.review_winner
        if not best:raise ValueError('当前尚无已完成的多图选模结果。')
        os.startfile(Path(best['report']).with_name('模型阈值对比.csv'))
    def predict(self):
        items=self.selected_tiles();limit=float(self.limit.get())
        if not .12<=limit<=1:raise ValueError('最低置信度范围为 0.12 至 1')
        if any(r['state']!='未识别' for r in items) and not messagebox.askyesno('重新识别','识别会生成新的工作草稿。识别前补画的人工杆位及已完成审核的历史版本会保留。继续？'):return
        weights=[self.mmap[self.model.get()]]
        if self.optional.get()!='仅主模型' and self.mmap[self.optional.get()] not in weights:weights.append(self.mmap[self.optional.get()])
        return self.launch('识别',dict(models=weights,threshold=limit,images=[dict(id=r['id'],stamp=r['stamp']) for r in items]))
    def cad_settings(self,t):
        pr=self.db.one('select * from project where id=?',t['project'])
        if not Path(pr['template']).is_file():raise ValueError('请先选择本项目的工程参照图')
        return dict(tile=t['id'],stamp=t['stamp'],template=pr['template'])
    def cad_import(self):
        t=self.single();c=self.cad_settings(t)
        dwg=pathask('*.dwg *.dxf','选择已保存的复核图')
        if not dwg:return
        csv=pathask('*.csv','选择同一轮候选 CSV')
        if csv:return self.launch('CAD导入',dict(**c,dwg=dwg,csv=csv))
    def cad_export(self):
        t=self.single();c=self.cad_settings(t)
        opts=form(self,'出图设置',[('radius','CAD 圆半径（工程米）','1.05',str),('lineweight','线宽（毫米）','0.60',['0.60','0.30']),
            ('layer','正式成果图层','HUMAN_CONFIRMED',str),('color','正式圆 ACI 颜色（1 为红）','1',str),
            ('ids','显示编号',True,bool),('attach','附加原 TIFF',True,bool)])
        if opts:
            opts['lineweight']=round(float(opts['lineweight'])*100);opts['radius']=float(opts['radius']);opts['color']=int(opts['color'])
            if not 0<opts['radius']<1000 or not 1<=opts['color']<=255 or not opts['layer'].strip():raise ValueError('请检查圆半径、图层及颜色')
            return self.launch('导出',dict(**c,**opts))
    def model_details(self):
        path=self.models.selection()
        if path:
            row=self.db.one('select * from model where path=?',path[0])
            messagebox.showinfo(row['name'],row['path']+'\n\n验证与训练来源\n'+row['source'])
    def versions(self):
        t=self.single()
        versions=self.db.query('select * from review where tile=? order by version desc',t['id'])
        if not versions:raise ValueError('此图尚无正式审核版本')
        top=tk.Toplevel(self);top.title('审核版本 · '+Path(t['path']).name)
        tv=tree(top,[('版本',55),('时间',110),('审核统计',330)],8)
        setrows(tv,[(r['version'],(r['version'],stamp(r['created']),stats(json.loads(r['data'])))) for r in versions])
        def restore_draft():
            sel=tv.selection()
            if len(sel)!=1:return
            record=next(r for r in versions if str(r['version'])==sel[0])
            if messagebox.askyesno('载入工作草稿','将所选版本载入工作草稿，现有正式版本保留。',parent=top):
                self.db.update(t['id'],t['stamp'],json.loads(record['data']),model=record['model'])
                top.destroy();self.open_review_tile(t)
        button(top,'将所选版本载入草稿',restore_draft)
    def add_model(self):
        path=pathask('*.pt','选择可信的本地 YOLO 权重')
        if path:
            p=Path(path).resolve()
            with self.db.db:self.db.db.execute('insert or ignore into model values(?,?,?,?,?)',(str(p),p.stem+' '+p.parent.parent.name,'{}','手动导入',time.time()))
            if not self.db.default():
                with self.db.db:
                    self.db.db.execute("update pref set value=? where key='default'",(str(p),))
                    self.db.db.execute("insert or ignore into pref values('fixed_parent',?)",(str(p),))
            self.refresh()
    def set_default(self):
        sel=self.models.selection()
        if len(sel)!=1:raise ValueError('请选择一个模型')
        if not Path(sel[0]).is_file():raise FileNotFoundError(sel[0])
        if messagebox.askyesno('设为默认模型','确认以后默认使用所选权重？\n'+sel[0]):
            with self.db.db:self.db.db.execute("update pref set value=? where key='default'",(sel[0],))
            self.model.set('');self.refresh()
    def train(self,history_only=False):
        ids=() if history_only else self.training.selection()
        if not ids and not history_only:raise ValueError('请勾选或多选已完整审核的图幅')
        decision=None
        if self.auto_parent.get():
            decision=champion(self.db)
            if not decision:raise ValueError('当前没有可比的验证成绩，请先评估一个正式模型，或取消自动选择。')
            weights=decision['weights']
        elif self.fixed_parent():
            weights=self.fixed_parent()
            if not Path(weights).is_file():raise FileNotFoundError(weights)
            decision={'mode':'fixed','weights':weights}
        else:weights=next(iter(self.models.selection()),self.db.default())
        n=self.epochs.get()
        if not 1<=n<=500:raise ValueError('轮数范围为 1 至 500')
        items=[self.db.image(int(i)) for i in ids]
        c=dict(weights=weights,epochs=min(2,n) if self.smoke.get() else n,smoke=self.smoke.get(),reviews=[dict(tile=r['id'],version=r['version']) for r in items])
        c['parent_selection']=decision or {'mode':'manual','weights':weights}
        reserved=None if c['smoke'] else choose_holdout(self.db,c['reviews'])
        c['proposed_holdout']=reserved
        detail='\n'.join(f"{'独立验证' if reserved and r['id']==reserved['tile'] else '训练'}　{Path(r['path']).name}　审核 V{r['version']}" for r in items)
        if len(items)>1 and not reserved and not c['smoke']:
            detail+='\n本批没有可新增的独立图幅，沿用现有验证区。'
        if messagebox.askyesno('确认本地训练',f"{detail}\n\n加入历史样本，训练 {c['epochs']} 轮。\n初始权重：{weights}\n固定验证区：{Path(CFG['val']).name}"):
            return self.launch('训练',c)
    def refresh_jobs(self):
        items=self.db.query('select * from job order by created desc')
        setrows(self.jobs,[(r['id'],(r['id'],r['kind'],r['state'],stamp(r['created']),r['message'])) for r in items])
    def job(self):
        s=self.jobs.selection()
        if not s:raise ValueError('请选择一个任务')
        return self.db.one('select * from job where id=?',s[0])
    def log(self):
        if not self.jobs.selection():return
        r=self.job();folder=jobdir(r['id']);text=''
        p=folder/'运行.log'
        if p.exists():
            with p.open('rb') as f:
                f.seek(max(0,p.stat().st_size-6500));text=f.read().decode('utf8','replace')
            text=text.replace('\x1b[K','').replace('\r','\n')
        progress=folder/'progress.json'
        detail=''
        if progress.exists():
            m=load(progress);detail=f"　{m.get('arm','')} Epoch {m['epoch']}/{m['total']}　损失 {m['loss']:.3f}　{m['gpu']}"
        self.jobinfo.set(r['state']+detail+'　'+r['message'])
        self.logs.configure(state='normal');self.logs.delete('1.0','end');self.logs.insert('end',text);self.logs.see('end');self.logs.configure(state='disabled')
    def open_job(self):
        r=self.job();folder=jobdir(r['id']);os.startfile(folder/'CAD' if (folder/'CAD').is_dir() else folder)
    def save_cad(self):
        r=self.job()
        if r['kind'] not in ('导出','导出黄线') or r['state']!='完成':raise ValueError('请选择已回读校验通过的出图任务')
        folder=filedialog.askdirectory(title='选择交付文件夹')
        if not folder:return
        src=jobdir(r['id'])/'CAD'
        if r['kind']=='导出黄线':
            prefix='项目黄线'
            files=('yellow_lines.dwg',)
        else:
            prefix=Path(load(src/'export.json')['image']).stem
            files=('review.dwg','review.dxf','candidates.csv','verification.json','export.json')
        dest=Path(folder)/(prefix+'_'+r['id'])
        dest.mkdir()
        for name in files:
            shutil.copy2(src/name,dest/name)
        os.startfile(dest)
    def stop(self):
        r=self.job()
        if r['kind'] not in ('训练','恢复','基线学习率对照') or r['state'] not in ('排队','运行中'):raise ValueError('请选择正在运行的训练')
        (jobdir(r['id'])/'stop.request').touch()
    def resume(self):
        r=self.job()
        if r['kind']=='基线学习率对照' and r['state'] in ('中断','失败','已停止'):
            c=json.loads(r['config'])
            return self.launch(r['kind'],dict(c,trial_origin=c.get('trial_origin',r['id'])))
        if r['kind'] not in ('训练','恢复') or r['state'] not in ('中断','失败','已停止'):raise ValueError('请选择已停止或中断的训练')
        key=json.loads(r['config']).get('resume',r['id'])
        checkpoint(key,r['id'])
        return self.launch('恢复',dict(resume=key,attempt=r['id']))
    def apply_cad(self):
        r=self.job()
        if r['kind']!='CAD导入' or r['state']!='完成':raise ValueError('请选择已完成解析的 CAD 导入任务')
        c=json.loads(r['config']);points=load(jobdir(r['id'])/'preview.json')
        t=self.db.image(c['tile'])
        if messagebox.askyesno('CAD 差异预览',stats(points)+'\n\n应用到工作草稿？可在影像中检查后完成审核。'):
            self.db.update(t['id'],c['stamp'],points);self.open_review_tile(t)
    def poll(self):
        for key in tuple(self.jobs_seen):
            r=self.db.one('select * from job where id=?',key)
            if r['state'] in ('完成','失败','中断','已停止'):
                self.jobs_seen.remove(key);self.refresh_jobs();self.refresh()
                if r['state']=='完成' and r['kind']=='识别':
                    images=json.loads(r['config'])['images']
                    if self.page=='影像复核' and self.viewer.r:
                        for item in images:
                            if item['id'] in self.viewer.drafts:self.viewer.reload_state(item['id'])
                    else:self.open_review_tile(self.db.image(images[0]['id']))
        if self.page=='任务记录':
            self.refresh_jobs();self.log()
        self.poll_timer=self.after(1600,self.poll)

if __name__=='__main__':
    try:Studio().mainloop()
    except Exception:
        msg=traceback.format_exc()
        (HOME_DIR/'启动错误.log').write_text(msg,encoding='utf8')
        messagebox.showerror('启动失败',msg)

