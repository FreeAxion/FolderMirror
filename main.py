import os
import queue
import shutil
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path
from send2trash import send2trash
from core import scan, validate_roots, copy_item, ensure_no_links, linked

LABELS = {'name_only': '同名大文件（未比较内容）', 'same': '内容相同', 'folder': '同名文件夹（未比较内部）', 'missing': '另一栏不存在',
          'changed': '内容不同', 'conflict': '文件/文件夹冲突', 'link': '链接（不操作）', 'error': '读取失败'}
COLORS = {'name_only': '#d9efdd', 'same': '#d9efdd', 'folder': '#d9efdd', 'missing': '#ffdada', 'changed': '#fff0b8',
          'conflict': '#ead8fa', 'link': '#e3e6eb', 'error': '#e3e6eb'}


class App:
    def __init__(self, root):
        self.root = root
        root.title('双栏文件备份 · FolderMirror')
        root.geometry('1160x740')
        root.minsize(850, 520)
        self.events = queue.Queue()
        self.busy = False
        self.roots = None
        self.history = []
        self.rows = []
        self.suppress = False
        self.active = 0
        self.controls = []
        self.paths = [tk.StringVar(), tk.StringVar()]
        self.status = tk.StringVar(value='请选择主设备和备份设备文件夹，然后点击“扫描 / 刷新”。')
        ttk.Label(root, text='双栏文件备份', font=('Microsoft YaHei UI', 20, 'bold')).pack(anchor='w', padx=20, pady=(16, 4))
        ttk.Label(root, text='单向备份：主设备 → 备份设备    |    绿色：同名/相同    红色：缺少    黄色：内容不同    紫色：类型冲突').pack(anchor='w', padx=20, pady=4)
        panel = ttk.Frame(root, padding=12)
        panel.pack(fill='both', expand=True)
        self.trees = []
        self.locations = []
        for side, title in enumerate(['主设备（动态更新目录）', '备份设备（备份目录）']):
            box = ttk.LabelFrame(panel, text=title, padding=8)
            box.grid(row=0, column=side, sticky='nsew', padx=5)
            panel.columnconfigure(side, weight=1)
            entry = ttk.Entry(box, textvariable=self.paths[side])
            entry.pack(fill='x')
            self.controls.append(entry)
            self.button(box, '选择文件夹…', lambda s=side: self.choose(s)).pack(anchor='e', pady=5)
            location = ttk.Label(box, text='尚未扫描', wraplength=480)
            location.pack(fill='x', pady=4)
            self.locations.append(location)
            table = ttk.Frame(box)
            table.pack(fill='both', expand=True)
            tree = ttk.Treeview(table, columns=('name', 'type', 'state'), show='headings', selectmode='extended')
            for col, heading, width in [('name', '名称（含扩展名）', 230), ('type', '类型', 65), ('state', '比较结果', 180)]:
                tree.heading(col, text=heading)
                tree.column(col, width=width, minwidth=55)
            scroll = ttk.Scrollbar(table, orient='vertical', command=tree.yview)
            tree.configure(yscrollcommand=scroll.set)
            tree.pack(side='left', fill='both', expand=True)
            scroll.pack(side='right', fill='y')
            for state, color in COLORS.items():
                tree.tag_configure(state, background=color)
            tree.bind('<<TreeviewSelect>>', lambda e, s=side: self.select(s))
            tree.bind('<Double-1>', lambda e, s=side: self.enter(s, e))
            self.trees.append(tree)
        panel.rowconfigure(0, weight=1)
        bar = ttk.Frame(root, padding=(18, 5))
        bar.pack(fill='x')
        for text, command in [('扫描 / 刷新', self.start_scan), ('返回上一级', self.back), ('复制到备份设备', lambda: self.operate('copy')), ('删除选中项', lambda: self.operate('delete')), ('一键删除', lambda: self.operate('prune')), ('一键备份', lambda: self.operate('backup'))]:
            self.button(bar, text, command).pack(side='left', padx=4)
        ttk.Label(root, text='支持 Ctrl / Shift 多选。双击同名文件夹，两栏一起进入；一键操作只比较当前层。').pack(anchor='w', padx=20, pady=5)
        ttk.Label(root, textvariable=self.status, wraplength=1100).pack(anchor='w', padx=20, pady=(5, 15))
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.after(60, self.pump)

    def button(self, parent, text, command):
        b = ttk.Button(parent, text=text, command=command)
        self.controls.append(b)
        return b

    def choose(self, side):
        folder = filedialog.askdirectory(title='选择' + ('主设备' if side == 0 else '备份设备'))
        if folder:
            self.paths[side].set(folder)

    def pump(self):
        try:
            while True:
                self.events.get_nowait()()
        except queue.Empty:
            pass
        self.root.after(60, self.pump)

    def ask(self, fn):
        event = threading.Event()
        result = []
        def call():
            try:
                result.append(fn())
            finally:
                event.set()
        self.events.put(call)
        event.wait()
        return result[0] if result else False

    def run(self, job, done):
        self.busy = True
        for b in self.controls:
            b.configure(state='disabled')
        def worker():
            try:
                result, error = job(), None
            except Exception as exc:
                result, error = None, str(exc)
            def finish():
                self.busy = False
                for b in self.controls:
                    b.configure(state='normal')
                if error:
                    self.status.set('操作未完成：' + error)
                    messagebox.showerror('操作未完成', error)
                else:
                    done(result)
            self.events.put(finish)
        threading.Thread(target=worker, daemon=True).start()

    def start_scan(self):
        if self.busy:
            return
        try:
            if not all(p.get().strip() for p in self.paths):
                raise ValueError('请先选择两个目录。')
            roots = validate_roots(*(p.get() for p in self.paths))
            if roots != self.roots:
                self.roots = roots
                self.current = roots
                self.history = []
            self.check_current()
        except Exception as e:
            messagebox.showerror('目录不可用', str(e))
            return
        self.rows = []
        for tree in self.trees:
            tree.delete(*tree.get_children())
        self.status.set('正在比较目录；大于 100 MB（104,857,600 字节）的同名文件仅比较名称及扩展名…')
        self.run(lambda: scan(*self.current), self.render)

    def check_current(self):
        validate_roots(*self.roots)
        for p, base in zip(self.current, self.roots):
            if not p.is_dir() or (p.resolve() != base and base not in p.resolve().parents):
                raise OSError('目录已断开或位置发生变化，请重新选择。')

    def render(self, rows):
        self.rows = rows
        for s, tree in enumerate(self.trees):
            tree.delete(*tree.get_children())
            self.locations[s].configure(text=str(self.current[s]))
            for i, row in enumerate(rows):
                p, state = row[s], row[2]
                if p:
                    tree.insert('', 'end', iid=str(i), values=(p.name, '文件夹' if p.is_dir() else '文件', LABELS[state]), tags=(state,))
        self.status.set(f'比较完成，共 {len(rows)} 个名称。大于 100 MB 的同名文件未比较内容，一键备份不自动覆盖；绿色文件夹仅表示同名。')

    def select(self, side):
        if self.trees[side].selection():
            self.active = side
            other = self.trees[1-side]
            other.selection_remove(*other.selection())

    def enter(self, side, event):
        if self.busy:
            return
        iid = self.trees[side].identify_row(event.y)
        if iid and self.rows[int(iid)][2] == 'folder':
            self.history.append(self.current)
            self.current = self.rows[int(iid)][:2]
            self.start_scan()

    def back(self):
        if not self.busy and self.history:
            self.current = self.history.pop()
            self.start_scan()

    def permanent_prompt(self, p):
        win = tk.Toplevel(self.root)
        win.title('无法放入回收站')
        win.transient(self.root)
        win.grab_set()
        answer = [False]
        flag = tk.BooleanVar()
        ttk.Label(win, text=f'此项目无法放入回收站，是否永久删除？\n永久删除无法通过回收站恢复。\n\n{p}', wraplength=550, padding=20).pack()
        ttk.Checkbutton(win, text='本次使用不再提示（后续回收失败时允许永久删除）', variable=flag).pack(padx=20)
        def accept():
            answer[0] = True
            self.suppress = flag.get()
            win.destroy()
        ttk.Button(win, text='永久删除', command=accept).pack(side='left', padx=20, pady=20)
        ttk.Button(win, text='跳过', command=win.destroy).pack(side='right', padx=20, pady=20)
        self.root.wait_window(win)
        return answer[0]

    def remove(self, p):
        ensure_no_links(p)
        try:
            send2trash(str(p))
        except Exception:
            if not p.exists():
                return
            if not self.suppress and not self.ask(lambda: self.permanent_prompt(p)):
                raise OSError('用户跳过删除：' + str(p))
            ensure_no_links(p)
            shutil.rmtree(p) if p.is_dir() else p.unlink()

    def operate(self, mode):
        if self.busy or not self.rows:
            return
        if tuple(p.get() for p in self.paths) != tuple(str(p) for p in self.roots):
            # Resolve harmless slash/case differences, but reject a genuinely changed selection.
            try:
                if validate_roots(*(p.get() for p in self.paths)) != self.roots:
                    raise ValueError()
            except Exception:
                messagebox.showinfo('请刷新', '目录选择已变化，请先扫描 / 刷新。')
                return
        side = self.active
        if mode == 'copy' and side != 0:
            messagebox.showinfo('单向备份', '只能从主设备复制到备份设备。')
            return
        if mode == 'prune':
            items = [r for r in self.rows if r[0] is None and r[2] == 'missing']
            side = 1
        elif mode == 'backup':
            items = [r for r in self.rows if r[0] and (r[1] is None and r[2] == 'missing' or r[2] == 'changed')]
            side = 0
        else:
            items = [self.rows[int(i)] for i in self.trees[side].selection()]
        if not items:
            messagebox.showinfo('无需操作', '没有符合条件的项目，或尚未选中项目。')
            return
        deleting = mode in ('delete', 'prune')
        title = '确认删除' if deleting else '确认备份'
        names = '\n'.join(r[side].name for r in items[:12])
        warning = ('将删除主设备中的原始数据！\n' if deleting and side == 0 else '')
        detail = '优先放入回收站；不支持时会另行提示。' if deleting else '复制到备份设备；不同内容的文件将更新。已有文件夹合并，类型冲突跳过。'
        if not messagebox.askyesno(title, f'{warning}当前目录下共 {len(items)} 项：\n{names}\n\n{detail}\n是否继续？', default='no'):
            return
        overwrite_all = [mode == 'backup']
        def overwrite(src, dst):
            if overwrite_all[0]:
                return True
            choice = self.ask(lambda: messagebox.askyesnocancel('同名文件覆盖', f'是否覆盖备份中的文件？\n{dst}\n\n大于 100 MB 的同名文件未比较内容。\n是：覆盖；否：跳过；取消：停止后续复制。', default='no'))
            if choice is None:
                raise InterruptedError('用户取消后续复制')
            return choice
        def job():
            errors = []
            for r in items:
                try:
                    self.check_current()
                    p = r[side]
                    self.events.put(lambda p=p: self.status.set('正在处理：' + str(p)))
                    if deleting:
                        if mode == 'prune' and (self.current[0] / p.name).exists():
                            raise OSError('主设备已出现同名项，跳过删除：' + p.name)
                        self.remove(p)
                    else:
                        copy_item(p, self.current[1] / p.name, overwrite)
                except InterruptedError as e:
                    errors.append(str(e))
                    break
                except Exception as e:
                    errors.append(str(e))
            return errors
        def done(errors):
            if errors:
                messagebox.showwarning('处理结束，部分项目未完成', '\n'.join(errors)[:6000])
            else:
                messagebox.showinfo('处理结束', '操作已完成；未选择覆盖的文件保持原样。')
            self.start_scan()
        self.run(job, done)

    def close(self):
        if self.busy:
            messagebox.showinfo('正在处理', '请等待当前扫描或文件操作完成后再退出。')
        else:
            self.root.destroy()


if __name__ == '__main__':
    root = tk.Tk()
    ttk.Style().theme_use('vista')
    App(root)
    root.mainloop()
