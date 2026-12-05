"""Project-level review polylines, independent of pole drafts and audit versions."""
import json
import math
import tkinter as tk
from tkinter import ttk

from rasterio.crs import CRS
from rasterio.warp import transform


def projected_vertices(vertices, source, target):
    source, target = CRS.from_user_input(source), CRS.from_user_input(target)
    if source == target:
        return vertices
    xs, ys = zip(*vertices)
    east, north = transform(source, target, xs, ys)
    return list(zip(east, north))


class YellowPen:
    color = '#FFE127'
    review_help = '左键新增 / 恢复\n右键点按排除，拖动画红线'
    draw_help = '左键逐点画，右键或回车收笔\n左键拖画，松开保存，中键平移'

    def __init__(self, viewer, parent):
        self.viewer = viewer
        self.cv = viewer.cv
        self.enabled = tk.BooleanVar(value=False)
        self.help_text = tk.StringVar(value=self.review_help)
        bar = ttk.Frame(parent)
        bar.pack(fill='x', pady=3)
        self.draw_button = ttk.Checkbutton(bar, text='画黄线', variable=self.enabled, command=self.toggle,
                                           state='disabled')
        self.draw_button.pack(side='left')
        self.export_button = ttk.Button(bar, text='导出黄线 DWG', width=0, command=self.export, state='disabled')
        self.export_button.pack(side='right')
        self.project = None
        self.path = []
        self.suppressed = []
        self.undone_vertices = []
        self.pressed = None
        self.dragged = False

    def hint(self, text):
        self.viewer.info.set(text)

    def toggle(self):
        self.viewer.cancel_move()
        self.viewer.right_start = self.viewer.ink_item = None
        if self.enabled.get():
            self.help_text.set(self.draw_help)
            self.cv.focus_set()
        else:
            self.finish()
            self.help_text.set(self.review_help)
        self.viewer.show_badge()

    def open(self, project):
        if self.project != project:
            self.suppressed.clear()
        self.project = project
        self.draw_button.state(['!disabled'])
        self.export_button.state(['!disabled'])
        self.cv.delete('yellow')
        for row in self.viewer.db.yellow_lines(project):
            self.display(row)

    def reset(self):
        self.cancel()
        self.project = None
        self.suppressed.clear()
        self.enabled.set(False)
        self.help_text.set(self.review_help)
        self.draw_button.state(['disabled'])
        self.export_button.state(['disabled'])
        self.cv.delete('yellow')

    def screen_coords(self, vertices):
        v = self.viewer
        inverse = v.r.map_inverse
        ox, oy = v.origin
        coords = []
        for point in vertices:
            x, y = inverse * point
            coords.extend((ox+x*v.scale, oy+y*v.scale))
        return coords

    def display(self, row):
        vertices = projected_vertices(json.loads(row['vertices']), row['crs'], self.viewer.r.map_crs)
        self.cv.create_line(self.screen_coords(vertices), fill=self.color, width=3,
                            capstyle=tk.ROUND, joinstyle=tk.ROUND, tags=('yellow', f"yellow_{row['id']}"))
        self.cv.tag_raise('mark')
        self.cv.tag_raise('tile_badge')

    def append(self, x, y):
        v = self.viewer
        if not (0 <= x < self.cv.winfo_width() and 0 <= y < self.cv.winfo_height()):
            return
        xy = v.layout_map.transform * ((x-v.origin[0])/v.scale, (y-v.origin[1])/v.scale)
        if self.path and xy == self.path[-1]:
            return
        self.path.append(xy)
        self.undone_vertices.clear()
        self.cv.delete('yellow_guide')
        if len(self.path) <= 2:
            self.render_path()
        else:
            self.cv.insert('yellow_path', 'end', f'{x} {y}')

    def render_path(self):
        self.cv.delete('yellow_path')
        self.cv.delete('yellow_guide')
        if not self.path:
            return
        xy = self.screen_coords(self.path)
        if len(xy)==2:
            x, y = xy
            self.cv.create_oval(x-2, y-2, x+2, y+2, fill=self.color, outline='',
                                tags=('yellow','yellow_path'))
        else:
            self.cv.create_line(xy, fill=self.color, width=3, capstyle=tk.ROUND, joinstyle=tk.ROUND,
                                tags=('yellow','yellow_path'))

    def hover(self, event):
        self.cv.delete('yellow_guide')
        if event is not None and self.path and self.pressed is None:
            x, y = self.screen_coords(self.path[-1:])
            self.cv.create_line(x, y, event.x, event.y, fill=self.color, dash=(4,3),
                                tags=('yellow','yellow_guide'))

    def press(self, event):
        if not self.viewer.r:
            return
        if not self.path and not any(self.viewer.editable(k) for k in self.viewer.owners_at(event.x,event.y)):
            self.hint('请从已显示的影像上开始画黄线。')
            return
        self.cv.focus_set()
        self.pressed = event.x, event.y
        self.dragged = False
        self.append(event.x, event.y)

    def motion(self, event):
        if self.pressed is None:
            return
        if not self.dragged and math.dist(self.pressed,(event.x,event.y)) < 3:
            return
        self.dragged = True
        self.append(event.x, event.y)

    def release(self, event):
        if self.pressed is None:
            return
        self.motion(event)
        self.pressed = None
        if self.dragged:
            self.finish()

    def cancel(self):
        self.pressed = None
        self.dragged = False
        self.path.clear()
        self.undone_vertices.clear()
        self.render_path()

    def finish(self):
        if len(self.path)>=2:
            v = self.viewer
            key = v.db.add_yellow_line(self.project, v.r.map_crs.to_string(), self.path)
            # Keep the current canvas geometry, including the display transform of any intervening pan.
            self.cv.addtag_withtag(f'yellow_{key}', 'yellow_path')
            self.cv.dtag('yellow_path', 'yellow_path')
            self.suppressed.clear()
            self.hint(f'黄线已保存，共 {len(self.path)} 个顶点。')
        self.cancel()

    def history(self, step):
        if self.project is None:
            return
        if self.path or self.undone_vertices:
            if step<0 and self.path:
                self.undone_vertices.append(self.path.pop())
            elif step>0 and self.undone_vertices:
                self.path.append(self.undone_vertices.pop())
            self.pressed = None
            self.dragged = False
            self.render_path()
        elif step<0:
            row = self.viewer.db.one('select id,crs,vertices from yellow_line where project=? and active=1 order by id desc limit 1',self.project)
            if row:
                self.viewer.db.set_yellow_line_active(self.project, row['id'], False)
                self.suppressed.append(row)
                self.cv.delete(f"yellow_{row['id']}")
                self.hint('已撤销上一条黄线。')
        elif self.suppressed:
            row = self.suppressed[-1]
            self.viewer.db.set_yellow_line_active(self.project, row['id'], True)
            self.suppressed.pop()
            self.display(row)
            self.hint('已恢复黄线。')

    def export(self):
        if self.project is None:
            raise ValueError('请先打开需要导出黄线的项目图幅。')
        self.finish()
        return self.viewer.app.launch('导出黄线', dict(tile=self.viewer.i))
