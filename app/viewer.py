import json
import math
import tkinter as tk
from pathlib import Path
from tkinter import ttk, messagebox
from uuid import uuid4
from PIL import Image, ImageTk
from catalog import pole, stats, status
from mosaic import BACKGROUND, ProjectMap, RasterThread, paste_frame, screen_crop
from yellow_lines import YellowPen

class Viewer(ttk.Frame):
    def __init__(self,master,app):
        super().__init__(master)
        self.app=app;self.db=app.db;self.i=None;self.r=None;self.selected=None
        self.layout_map=None
        self.drafts={}
        self.order=[]
        self.neighbour_edits=set()
        self.undo_order=[];self.redo_order=[]
        self.fit_mode=None
        self.info=tk.StringVar();self.count=tk.StringVar()
        self.search=tk.StringVar();self.radius=tk.DoubleVar(value=1.05)
        self.columnconfigure(0,weight=1);self.rowconfigure(1,weight=1)
        bar=ttk.Frame(self);bar.grid(row=0,column=0,sticky='ew',pady=(0,6))
        self.previous_button=ttk.Button(bar,text='上一幅',width=6,state='disabled',
                                       command=lambda:self.app.browse_review(forward=False))
        self.next_button=ttk.Button(bar,text='下一幅',width=6,state='disabled',
                                   command=lambda:self.app.browse_review(forward=True))
        for button in (self.previous_button,self.next_button):button.pack(side='left',padx=2)
        self.focus_button=ttk.Button(bar,text='专注看图（Esc 返回）',command=lambda:self.app.set_review_focus(True))
        self.focus_button.pack(side='left',padx=2)
        for text,cmd in [('定位本幅',self.fit),('查看全项目',self.fit_project),('撤销',lambda:self.history(-1)),('重做',lambda:self.history(1))]:
            ttk.Button(bar,text=text,command=cmd,width=0).pack(side='left',padx=2)
        self.finish_button=ttk.Button(bar,text='完成本幅审核',command=self.finish,style='Accent.TButton')
        self.finish_button.pack(side='right')
        body=ttk.Frame(self);body.grid(row=1,column=0,sticky='nsew')
        self.cv=tk.Canvas(body,bg=BACKGROUND,highlightthickness=0,cursor='hand2');self.cv.pack(side='left',fill='both',expand=True)
        right=ttk.Frame(body,width=224,padding=(12,0,0,0));right.pack(side='right',fill='y')
        right.pack_propagate(False)
        self.toolbar=bar;self.details=right
        ttk.Label(right,text='本幅杆位明细',style='Title.TLabel').pack(anchor='w')
        entry=ttk.Entry(right,textvariable=self.search,width=23);entry.pack(fill='x',pady=5);entry.bind('<Return>',lambda e:self.find())
        ttk.Button(right,text='按编号定位',command=self.find).pack(fill='x')
        self.list=tk.Listbox(right,width=25,height=10,exportselection=False,relief='flat',font=('Microsoft YaHei UI',9))
        self.list.pack(fill='both',expand=True,pady=6)
        self.list.bind('<<ListboxSelect>>',self.choose)
        self.save_neighbours_button=ttk.Button(right,text='保存邻图修改',command=self.save_neighbours)
        self.save_neighbours_button.pack(fill='x',pady=4)
        self.yellow=YellowPen(self,right)
        ttk.Label(right,textvariable=self.info,wraplength=205,justify='left').pack(anchor='w',pady=5)
        ttk.Label(right,text='影像标记半径（米）').pack(anchor='w')
        ttk.Spinbox(right,from_=.1,to=10,increment=.1,textvariable=self.radius,width=7,command=self.draw_marks).pack(anchor='w')
        ttk.Button(right,text='清除红线',command=self.clear_ink).pack(anchor='w',pady=5)
        ttk.Label(right,textvariable=self.yellow.help_text,wraplength=205).pack(anchor='w')
        self.status_label=ttk.Label(self,textvariable=self.count)
        self.status_label.grid(row=2,column=0,sticky='w',pady=(6,0))
        self.thread=RasterThread();self.thread.start()
        self.overviews={};self.detail=None;self.photo=None;self.read_errors={}
        self.pointer=None;self.badge_text='';self.saved_hint=''
        self.seq=0;self.ready=-1;self.pending=None;self.origin=(0,0);self.scale=.1;self.drag=None
        self.ink_view=(self.origin,self.scale)
        self.right_start=None;self.ink_item=None
        self.cv.bind('<Configure>',lambda e:self.redraw())
        self.cv.bind('<Motion>',self.hover)
        self.cv.bind('<Leave>',lambda e:self.hover(None))
        self.cv.bind('<MouseWheel>',self.wheel)
        self.cv.bind('<ButtonPress-1>',self.press)
        self.cv.bind('<ButtonPress-3>',self.right_press)
        self.cv.bind('<B3-Motion>',self.right_motion)
        self.cv.bind('<ButtonRelease-3>',self.right_release)
        self.cv.bind('<B1-Motion>',self.motion)
        self.cv.bind('<ButtonRelease-1>',self.release)
        self.cv.bind('<ButtonPress-2>',lambda e:self.start_drag(e,'pan'))
        self.cv.bind('<B2-Motion>',self.motion)
        self.cv.bind('<ButtonRelease-2>',lambda e:setattr(self,'drag',None))
        self.cv.bind('<Return>',lambda e:self.yellow.finish() if self.yellow.enabled.get() else None)
        self.timer=self.after(45,self.receive)

    @property
    def points(self):
        return self.drafts[self.i]['points'] if self.i is not None else []
    @property
    def stamp(self):
        return self.drafts[self.i]['stamp']

    def reset(self):
        self.yellow.reset()
        self.i=None;self.r=None;self.layout_map=None;self.order=[]
        self.drafts.clear();self.neighbour_edits.clear()
        self.overviews.clear();self.detail=None;self.photo=None;self.read_errors={}
        self.undo_order.clear();self.redo_order.clear();self.cancel_move()
        self.seq+=1;self.cv.delete('all');self.list.delete(0,'end')
        self.badge_text='';self.saved_hint=''
        self.info.set('');self.count.set('')
        self.finish_button.config(text='完成本幅审核')

    def load_row(self,row):
        draft=dict(row)
        draft['points']=json.loads(row['points'])
        self.drafts[row['id']]=draft

    def open(self,i,reset=True):
        self.yellow.finish()
        row=self.db.image(i)
        rows=self.db.query('select * from tile where project=? order by path,id',row['project'])
        paths={t['id']:t['path'] for t in rows}
        if self.layout_map is None or self.layout_map.paths!=paths or i not in self.layout_map.tiles:
            layout=ProjectMap(paths,i)
            self.reset()
            self.layout_map=layout
        self.detail=None;self.read_errors={}
        self.clear_ink()
        self.i=i;self.r=self.layout_map.tiles[i]
        self.order=[key for key in paths if key in self.layout_map.tiles and key!=i]+[i]
        for record in rows:self.load_row(record)
        self.undo_order.clear();self.redo_order.clear()
        self.saved_hint=''
        self.finish_button.config(text=f'完成 {self.r.path.stem} 复核')
        self.cancel_move();self.selected=None;self.refresh_list()
        if reset:self.fit()
        else:self.redraw()
        self.cv.config(cursor='crosshair')
        if self.layout_map.errors:
            self.info.set('暂时无法显示：'+'、'.join(Path(paths[k]).name for k in self.layout_map.errors))
        else:
            self.info.set('滚轮缩放，拖动空白处或按住中键平移。')
        self.yellow.open(row['project'])
    def refresh_list(self):
        self.list.delete(0,'end')
        for p in self.points:self.list.insert('end',f"{p['id']}   {status(p)}")
        self.count.set(f"当前审核 {self.r.path.stem}　｜　{self.drafts[self.i]['state']}　｜　{stats(self.points)}")
    def fit(self):
        if self.r:self.fit_extent(self.r.bounds,'tile')
    def fit_project(self):
        if self.layout_map:self.fit_extent(self.layout_map.bounds,'project')
    def fit_extent(self,bounds,mode):
        left,top,right,bottom=bounds
        w=max(self.cv.winfo_width(),1);h=max(self.cv.winfo_height(),1)
        self.scale=min(w/(right-left),h/(bottom-top))*.98
        self.origin=((w-(right+left)*self.scale)/2,(h-(top+bottom)*self.scale)/2)
        self.fit_mode=mode
        self.redraw()
    def wheel(self,e):
        if not self.r:return
        self.fit_mode=None
        l,t,r,b=self.layout_map.bounds
        floor=min(.005,.8*self.cv.winfo_width()/(r-l),.8*self.cv.winfo_height()/(b-t))
        old=self.scale;self.scale=min(32,max(floor,old*(1.35 if e.delta>0 else 1/1.35)))
        ratio=self.scale/old
        self.origin=(e.x-(e.x-self.origin[0])*ratio,e.y-(e.y-self.origin[1])*ratio);self.redraw()
    def world(self,x,y,owner=None):
        tile=self.r if owner is None else self.layout_map.tiles[owner]
        return tile.from_map((x-self.origin[0])/self.scale,(y-self.origin[1])/self.scale)
    def screen(self,p,owner=None):
        tile=self.r if owner is None else self.layout_map.tiles[owner]
        u,v=tile.to_map(p['x'],p['y'])
        return self.origin[0]+u*self.scale,self.origin[1]+v*self.scale
    def view_size(self):
        return max(1,self.cv.winfo_width()),max(1,self.cv.winfo_height())
    def owners_at(self,x,y):
        u,v=(x-self.origin[0])/self.scale,(y-self.origin[1])/self.scale
        owners=[]
        for key in reversed(self.order):
            tile=self.layout_map.tiles[key]
            l,t,r,b=tile.bounds
            if l-1e-7<=u<=r+1e-7 and t-1e-7<=v<=b+1e-7 and tile.contains(*tile.from_map(u,v)):
                owners.append(key)
        return owners
    def redraw(self):
        if not self.r:return
        width,height=self.view_size()
        l,t,r,b=self.layout_map.bounds
        self.origin=(max(width/2-r*self.scale,min(width/2-l*self.scale,self.origin[0])),
                     max(height/2-b*self.scale,min(height/2-t*self.scale,self.origin[1])))
        old_origin,old_scale=self.ink_view
        if self.ink_view!=(self.origin,self.scale):
            ratio=self.scale/old_scale
            for tag in ('ink','yellow'):
                self.cv.scale(tag,*old_origin,ratio,ratio)
                self.cv.move(tag,self.origin[0]-old_origin[0],self.origin[1]-old_origin[1])
            self.ink_view=(self.origin,self.scale)
            self.right_start=None;self.ink_item=None
        self.seq+=1
        self.paint_cached()
        if self.pending is None:self.pending=self.after(20,self.render)
        self.draw_marks()
    def paint_cached(self):
        size=self.view_size()
        if self.detail and self.ready==self.seq and self.detail[1].size==size:
            image=self.detail[1]
        else:
            image=Image.new('RGB',size,BACKGROUND)
            for key in self.order:
                if key in self.overviews:
                    paste_frame(image,self.layout_map.tiles[key].bounds,self.overviews[key],self.origin,self.scale)
            if self.detail:paste_frame(image,*self.detail,self.origin,self.scale)
        photo=ImageTk.PhotoImage(image)
        if self.cv.find_withtag('raster'):
            self.cv.itemconfigure('raster',image=photo)
        else:
            self.cv.create_image(0,0,image=photo,anchor='nw',tags='raster')
            self.cv.tag_lower('raster')
        self.photo=photo
    def render(self):
        self.pending=None
        if not self.r:return
        self.thread.requests.put((self.layout_map,self.seq,self.order,self.origin,self.scale,self.view_size()))
    def receive(self):
        changed=False
        while not self.thread.results.empty():
            layout,seq,key,img,errors=self.thread.results.get()
            if layout is not self.layout_map or not self.r:continue
            if seq is None:
                self.overviews[key]=img
                if self.ready!=self.seq:changed=True
                continue
            if seq!=self.seq:continue
            self.read_errors=errors
            if errors:
                self.info.set('影像读取失败：'+'；'.join(f"{layout.tiles[k].path.name if k is not None else ''} {v}" for k,v in errors.items()))
            if img is None:continue
            self.detail=(key,img);changed=True
            self.ready=seq
        if changed:self.paint_cached()
        self.timer=self.after(45,self.receive)
    def display_radius(self):
        try:radius=max(.05,self.radius.get())
        except tk.TclError:radius=1.05
        grid=self.layout_map.transform
        return max(5,radius*self.scale/math.hypot(grid.a,grid.d))
    def hover(self,event):
        self.pointer=(event.x,event.y) if event is not None else None
        if self.yellow.enabled.get():self.yellow.hover(event)
        self.show_badge()
    def show_badge(self):
        if not self.r:return
        label=f'当前审核 {self.r.path.stem}'
        if self.yellow.enabled.get():label+='   ·   画黄线'
        if self.pointer:
            names=[self.layout_map.tiles[k].path.stem for k in self.owners_at(*self.pointer)]
            label+='   ·   指针 '+(' / '.join(names) if names else '图幅外')
        if self.saved_hint:label+='   ·   '+self.saved_hint
        if label!=self.badge_text:
            self.cv.delete('tile_badge')
            text=self.cv.create_text(12,10,text=label,anchor='nw',fill='white',tags='tile_badge')
            l,t,r,b=self.cv.bbox(text)
            box=self.cv.create_rectangle(l-5,t-3,r+5,b+3,fill='#14355D',outline='',tags='tile_badge')
            self.cv.tag_lower(box,text)
            self.badge_text=label
        self.cv.tag_raise('tile_badge')
    def visible_tiles(self):
        size=self.view_size()
        return [key for key in self.order
                if screen_crop(self.layout_map.tiles[key].bounds,self.origin,self.scale,size,(1,1))]
    def editable(self,key):
        # A cached preview uses the same transform as the pending sharp image.
        return key not in self.read_errors and (self.ready==self.seq or key in self.overviews)
    def draw_marks(self):
        self.cv.delete('mark')
        if not self.r:return
        radius=self.display_radius();w,h=self.view_size()
        for key in self.visible_tiles():
            tile=self.layout_map.tiles[key]
            coords=[(self.origin[0]+x*self.scale,self.origin[1]+y*self.scale) for x,y in tile.outline]
            active=key==self.i
            self.cv.create_polygon(coords,fill='',outline='#4CA6FF' if active else '#92A9BF',
                                   width=2 if active else 1,tags='mark')
            x,y=coords[0]
            self.cv.create_text(x+5,y+4,text=tile.path.stem,anchor='nw',fill='white',tags='mark')
            draft=self.drafts[key]
            for p in draft['points']:
                x,y=self.screen(p,key)
                if not -radius<x<w+radius or not -radius<y<h+radius:continue
                st=status(p)
                retained='#52eb9a' if draft['state'] in ('已完成审核','已纳入训练') or (p['score'] or 0)>=.5 else '#ffdb56'
                color={'新增':'#ff626b','移动':'#65ceff','排除':'#fc6969','保留':retained}[st]
                self.cv.create_oval(x-radius,y-radius,x+radius,y+radius,outline=color,width=2,tags='mark')
                if st=='排除':
                    for s in (-1,1):self.cv.create_line(x-radius,y-radius*s,x+radius,y+radius*s,fill=color,width=2,tags='mark')
                selected=self.selected==(key,p['id'])
                if selected or self.scale>.6:
                    self.cv.create_text(x+radius+2,y,text=p['id'],anchor='w',fill='white',tags='mark')
                if selected:self.cv.create_oval(x-radius-3,y-radius-3,x+radius+3,y+radius+3,outline='white',tags='mark')
        self.show_badge()
    def select(self,p,owner=None):
        owner=self.i if owner is None else owner
        self.selected=(owner,p['id']);self.draw_marks()
        name=self.layout_map.tiles[owner].path.stem
        score='' if p['score'] is None else f"　置信度 {p['score']:.3f}"
        self.info.set(f"{name} / {p['id']}　{status(p)}{score}\nE  {p['x']:.3f}\nN  {p['y']:.3f}")
    def center(self,p,owner=None):
        x,y=self.screen(p,owner)
        self.fit_mode=None
        self.origin=(self.origin[0]+self.cv.winfo_width()/2-x,self.origin[1]+self.cv.winfo_height()/2-y)
        self.select(p,owner);self.redraw()
    def choose(self,e):
        sel=self.list.curselection()
        if sel:self.center(self.points[sel[0]])
    def find(self):
        text=self.search.get().strip().lower()
        if text:
            for key in reversed(self.order):
                p=next((p for p in self.drafts[key]['points'] if text in p['id'].lower()),None)
                if p:
                    self.center(p,key)
                    return
    def start_drag(self,e,kind):
        self.drag=(kind,e.x,e.y,self.origin)
    def clear_ink(self):
        self.cv.delete('ink')
        self.right_start=None;self.ink_item=None
    def right_press(self,e):
        if self.yellow.enabled.get():
            self.yellow.finish()
            return
        if not self.r or not self.owners_at(e.x,e.y):return
        self.cancel_move()
        self.right_start=(e.x,e.y)
        self.ink_item=None
    def right_motion(self,e):
        if self.yellow.enabled.get():return
        if self.right_start is None:return
        if self.ink_item is None:
            if math.dist(self.right_start,(e.x,e.y))<5:return
            self.ink_item=self.cv.create_line(*self.right_start,e.x,e.y,fill='red',width=3,
                                              capstyle=tk.ROUND,joinstyle=tk.ROUND,tags='ink')
        else:
            self.cv.insert(self.ink_item,'end',f'{e.x} {e.y}')
    def right_release(self,e):
        if self.yellow.enabled.get():return
        if self.right_start is None:return
        self.right_motion(e)
        click=self.ink_item is None
        self.right_start=None;self.ink_item=None
        if click:self.press(e,exclude=True)
    def press(self,e,exclude=False):
        if not self.r:return
        if self.yellow.enabled.get():
            if not exclude:self.yellow.press(e)
            return
        self.cancel_move()
        hits=[]
        radius=self.display_radius()+4
        for owner in self.visible_tiles():
            if not self.editable(owner):continue
            for p in self.drafts[owner]['points']:
                distance=math.dist((e.x,e.y),self.screen(p,owner))
                if distance<=radius:hits.append((distance,owner,p))
        hits.sort(key=lambda hit:hit[0])
        if len(hits)>1:
            menu=tk.Menu(self,tearoff=0)
            for _,owner,p in hits:
                name=self.layout_map.tiles[owner].path.stem
                menu.add_command(label=f"{name} / {p['id']}　{status(p)}",
                                 command=lambda p=p,k=owner:self.pick(p,e,exclude,k,menu=True))
            menu.tk_popup(e.x_root,e.y_root);return
        if not hits:
            if not exclude:
                shown=any(self.editable(k) for k in self.owners_at(e.x,e.y))
                self.start_drag(e,'blank' if shown else 'pan')
            return
        _,owner,p=hits[0]
        self.pick(p,e,exclude,owner)
    def pick(self,p,e,exclude,owner,menu=False):
        self.select(p,owner)
        if exclude or p['rejected']:
            if p['rejected']!=exclude:
                self.save([dict(q,rejected=exclude) if q['id']==p['id'] else q for q in self.drafts[owner]['points']],owner)
            return
        if menu:
            self.info.set('已选 '+p['id']+'，请单击目标位置，或按 Esc 取消。')
            self.cv.bind('<ButtonPress-1>',self.place_selected)
        else:self.start_drag(e,'move')
    def cancel_move(self):
        self.drag=None;self.cv.delete('ghost')
        self.cv.bind('<ButtonPress-1>',self.press)
    def place_selected(self,e):
        self.cv.bind('<ButtonPress-1>',self.press);self.move_to(e)
    def move_to(self,e):
        if not self.selected:return
        owner,key=self.selected
        if not self.editable(owner):return
        tile=self.layout_map.tiles[owner]
        xy=self.world(e.x,e.y,owner)
        if tile.contains(*xy):
            self.save([dict(p,x=xy[0],y=xy[1]) if p['id']==key else p for p in self.drafts[owner]['points']],owner)
        else:self.info.set(f'杆位属于 {tile.path.stem}，请将圆心放在该图幅内。')
    def motion(self,e):
        if self.yellow.enabled.get() and self.yellow.pressed is not None:
            self.yellow.motion(e)
            return
        if not self.drag:return
        kind,x,y,origin=self.drag
        if kind=='blank':
            if math.dist((x,y),(e.x,e.y))<3:return
            kind='pan';self.drag=(kind,x,y,origin)
        if kind=='pan':
            self.fit_mode=None
            self.origin=(origin[0]+e.x-x,origin[1]+e.y-y);self.redraw()
        else:
            self.cv.delete('ghost');r=self.display_radius()
            self.cv.create_oval(e.x-r,e.y-r,e.x+r,e.y+r,outline='white',dash=(3,3),tags='ghost')
    def release(self,e):
        if self.yellow.enabled.get():
            self.yellow.release(e)
            return
        if self.drag and self.drag[0]=='blank':
            if math.dist(self.drag[1:3],(e.x,e.y))<3:
                owners=[k for k in self.owners_at(e.x,e.y) if self.editable(k)]
                if len(owners)==1:self.add_at(owners[0],e.x,e.y)
                elif owners:
                    menu=tk.Menu(self,tearoff=0)
                    for k in owners:
                        menu.add_command(label='新增到 '+self.layout_map.tiles[k].path.stem,
                                         command=lambda k=k:self.add_at(k,e.x,e.y))
                    menu.tk_popup(e.x_root,e.y_root)
        if self.drag and self.drag[0]=='move' and math.dist(self.drag[1:3],(e.x,e.y))>=2:self.move_to(e)
        self.drag=None;self.cv.delete('ghost')
    def add_at(self,owner,x,y):
        draft=self.drafts[owner]
        pos=self.world(x,y,owner)
        if not self.layout_map.tiles[owner].contains(*pos):return
        source={'before_prediction':True} if not draft['model'] else {}
        point=pole('H-'+uuid4().hex[:10],*pos,added=True,source=source)
        self.save(draft['points']+[point],owner)
    def save(self,points,owner):
        draft=self.drafts[owner]
        if points==draft['points']:return
        try:self.db.update(owner,draft['stamp'],points)
        except RuntimeError:
            self.reload_state(owner)
            raise
        self.reload_state(owner)
        self.undo_order.append((owner,self.drafts[owner]['cursor']))
        self.redo_order.clear()
        self.note_saved(owner)
    def reload_state(self,owner=None):
        owner=self.i if owner is None else owner
        self.load_row(self.db.image(owner))
        if owner==self.i:self.refresh_list()
        self.draw_marks()
    def note_saved(self,owner):
        name=self.layout_map.tiles[owner].path.stem
        if owner!=self.i:self.neighbour_edits.add(owner)
        self.saved_hint=f'{name} 草稿已保存'
        self.info.set(self.saved_hint)
        self.show_badge()
    def save_neighbours(self):
        if not self.r:return
        names=[];changed=[]
        for key in self.order:
            if key==self.i or key not in self.neighbour_edits:continue
            # Each gesture has already committed. Reread the saved draft rather
            # than writing an older in-memory snapshot over a newer edit.
            saved=self.db.image(key)
            name=self.layout_map.tiles[key].path.stem
            if saved['stamp']!=self.drafts[key]['stamp']:changed.append(name)
            else:names.append(name)
            self.load_row(saved)
        notes=[]
        if names:notes.append('已保存邻图：'+'、'.join(names))
        if changed:notes.append('已载入最新草稿：'+'、'.join(changed))
        self.saved_hint='　'.join(notes) if notes else '本次没有邻图修改'
        self.info.set(self.saved_hint)
        self.draw_marks()
    def history(self,step):
        if self.i is None:return
        if self.yellow.enabled.get():
            self.yellow.history(step)
            return
        stack,other=(self.undo_order,self.redo_order) if step<0 else (self.redo_order,self.undo_order)
        if step>0 and not stack and self.undo_order:return
        owner=stack[-1][0] if stack else self.i
        draft=self.drafts[owner]
        if stack and stack[-1][1]!=draft['cursor']:
            stack.clear()
            self.info.set('该图的编辑记录已更新，请重新选择操作。')
            return
        try:changed=self.db.undo(owner,step,stamp=draft['stamp'])
        except RuntimeError:
            self.undo_order.clear();self.redo_order.clear();self.reload_state(owner)
            raise
        if changed:
            if stack:stack.pop()
            self.reload_state(owner)
            other.append((owner,self.drafts[owner]['cursor']))
            self.note_saved(owner)
    def finish(self):
        if self.i is None:return
        tile,stamp=self.i,self.stamp
        name=self.r.path.stem
        if messagebox.askyesno('完成审核',f'{name}　{stats(self.points)}\n\n确认已完整检查 {name}？仅提交这一幅的正式审核版本。',parent=self):
            self.yellow.finish()
            try:self.db.finish(tile,stamp)
            except RuntimeError:
                self.reload_state(tile)
                raise
            if self.i==tile:
                self.reload_state()
                self.app.continue_review(tile)

