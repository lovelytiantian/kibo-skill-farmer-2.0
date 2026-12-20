"""Dependency-free Tk launcher, also the PyInstaller entry point."""

import ctypes
import platform
import queue
import threading
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

import bootstrap
import elevate
import user_data
from migration import initialize_user_data


HINTS = {
    'browse': '选择运行环境的保存位置。建议选一个空文件夹，方便以后查找或删除。',
    'install': '下载并安装本程序需要的运行文件。安装成功后会删除旧的运行环境和下载缓存。失败或取消时，已下载的文件会保留以便重试。',
    'check': '查看当前文件夹里是否已经安装完成，并用一张样例图片测试文字识别。不会操作游戏。',
    'open': '打开奇波助手主窗口。需要先完成安装并通过检查。日常使用也可以直接双击「奇波助手.exe」。',
    'pause': '暂停当前下载或检查。已经下载好的文件会保留，之后可以继续。',
    'resume': '从暂停的地方继续。',
    'cancel': '停止当前操作。未完成的安装会被清理，已经下载好的文件会保留。',
    'source': '选择下载运行组件的网站。如果一个网站连不上，可以换另一个再试。',
    'device': '普通电脑选 CPU。只有 NVIDIA 显卡并且检查通过时才选 GPU。',
    'path': '运行环境会安装到这个文件夹。',
}


class Launcher:
    def __init__(self, root):
        self.root = root
        self.events = queue.Queue()
        self.busy = False
        self.ready = None
        self.job = None
        self.action = None
        root.title('奇波助手 · 环境初始化')
        root.minsize(760, 590)
        root.protocol('WM_DELETE_WINDOW', self.close)
        try:
            saved = user_data.read_json(bootstrap.SETTINGS)
        except (OSError, ValueError):
            saved = {}
        if not isinstance(saved, dict):
            saved = {}
        source = saved.get('source')
        self.source = tk.StringVar(value=source if source in tuple(bootstrap.SOURCES) else 'PyPI')
        self.path = tk.StringVar(value=saved.get('path') or str(user_data.USER_DIR / 'runtime'))
        self.device = tk.StringVar(value='gpu' if saved.get('device') == 'gpu' else 'cpu')
        self.status = tk.StringVar()
        self.space = tk.StringVar()
        self.percent = tk.StringVar(value='0%')
        self.hint = tk.StringVar()
        self._hover_hint = None

        pane = ttk.Frame(root, padding=20)
        pane.pack(fill='both', expand=True)
        pane.columnconfigure(1, weight=1)
        pane.rowconfigure(7, weight=1)
        ttk.Label(pane, text='环境初始化', font=('Microsoft YaHei UI', 16, 'bold')).grid(
            row=0, column=0, columnspan=3, sticky='w')
        cpu, adapters = bootstrap.hardware()
        info = (f'{platform.system()} {platform.release()} · {platform.machine()} · {cpu}\n'
                f'显卡：{" / ".join(adapters) or "未检测到"}')
        ttk.Label(pane, text=info, wraplength=660).grid(
            row=1, column=0, columnspan=3, sticky='w', pady=10)
        ttk.Label(pane, text='安装位置').grid(row=2, column=0, sticky='w', padx=(0, 10))
        self.entry = ttk.Entry(pane, textvariable=self.path)
        self.entry.grid(row=2, column=1, sticky='ew')
        self.browse = ttk.Button(pane, text='选择文件夹', command=self.choose)
        self.browse.grid(row=2, column=2, padx=(8, 0))
        ttk.Label(pane, textvariable=self.space).grid(row=3, column=1, sticky='w', pady=4)
        ttk.Label(pane, text='下载来源').grid(row=4, column=0, sticky='w')
        options = ttk.Frame(pane)
        options.grid(row=4, column=1, columnspan=2, sticky='w')
        self.sources = ttk.Combobox(options, values=tuple(bootstrap.SOURCES),
                                    textvariable=self.source, width=12, state='readonly')
        self.sources.pack(side='left')
        ttk.Label(options, text='运行方式').pack(side='left', padx=(20, 8))
        cuda_candidate = not adapters or any('NVIDIA' in name.upper() for name in adapters)
        devices = ('cpu', 'gpu') if cuda_candidate else ('cpu',)
        if not cuda_candidate:
            self.device.set('cpu')
        self.devices = ttk.Combobox(options, values=devices, textvariable=self.device,
                                    state='readonly', width=6)
        self.devices.pack(side='left')
        ttk.Label(options, text='  GPU 需要 NVIDIA 显卡，并且检查通过后才能使用').pack(side='left')
        bar = ttk.Frame(pane)
        bar.grid(row=5, column=0, columnspan=3, sticky='ew', pady=(16, 0))
        bar.columnconfigure(0, weight=1)
        self.progress = ttk.Progressbar(bar, mode='determinate', maximum=100)
        self.progress.grid(row=0, column=0, sticky='ew')
        ttk.Label(bar, textvariable=self.percent, width=6).grid(row=0, column=1, padx=(8, 0))
        self.log = ScrolledText(pane, width=70, height=10, state='disabled', wrap='word')
        self.log.tag_configure('ok', foreground='#0066cc')
        self.log.grid(row=7, column=0, columnspan=3, sticky='nsew', pady=10)
        actions = ttk.Frame(pane)
        actions.grid(row=8, column=0, columnspan=3, sticky='ew')
        self.install = ttk.Button(actions, text='安装运行环境', command=lambda: self.start('install'))
        self.install.pack(side='left')
        self.test = ttk.Button(actions, text='检查安装结果', command=lambda: self.start('check'))
        self.test.pack(side='left', padx=10)
        self.pause = ttk.Button(actions, text='暂停', command=self.toggle_pause)
        self.pause.pack(side='left')
        self.cancel = ttk.Button(actions, text='取消', command=self.cancel_job)
        self.cancel.pack(side='left', padx=(10, 0))
        self.open = ttk.Button(actions, text='打开奇波助手', command=lambda: self.start('open'))
        self.open.pack(side='right')
        footer = ttk.Label(root, textvariable=self.hint, anchor='w', padding=(16, 8),
                           relief='sunken', wraplength=740, justify='left')
        footer.pack(fill='x', side='bottom')
        self._bind_hint(self.browse, 'browse')
        self._bind_hint(self.install, 'install')
        self._bind_hint(self.test, 'check')
        self._bind_hint(self.pause, 'pause')
        self._bind_hint(self.cancel, 'cancel')
        self._bind_hint(self.open, 'open')
        self._bind_hint(self.sources, 'source')
        self._bind_hint(self.devices, 'device')
        self._bind_hint(self.entry, 'path')
        self.path.trace_add('write', self.changed)
        self.device.trace_add('write', self.changed)
        self._set_busy_controls(False)
        self.changed()
        self.start('check')

    def _bind_hint(self, widget, key):
        widget.bind('<Enter>', lambda _event, name=key: self._show_hint(name))
        widget.bind('<Leave>', lambda _event, name=key: self._hide_hint(name))

    def _show_hint(self, key):
        if key == 'pause' and self.job and self.job.paused():
            key = 'resume'
        self._hover_hint = key
        self.hint.set(HINTS[key])

    def _hide_hint(self, key):
        if key == 'pause' and self._hover_hint == 'resume':
            key = 'resume'
        if self._hover_hint == key:
            self._hover_hint = None
            self.hint.set(self.status.get())

    def _set_status(self, text):
        self.status.set(text)
        if self._hover_hint is None:
            self.hint.set(text)

    def choose(self):
        directory = filedialog.askdirectory(parent=self.root, title='选择运行环境保存位置')
        if directory:
            self.path.set(directory)

    def changed(self, *_):
        if self.busy:
            return
        self.ready = None
        self.open.configure(state='disabled')
        self._set_status('选择安装位置后，请先安装运行环境，或检查是否已经装好。')
        device = self.device.get()
        try:
            gib = bootstrap.check_target(Path(self.path.get()), device)
            self.space.set(f'可用 {gib:.1f} GiB，安装需预留 {bootstrap.MIN_GIB[device]} GiB（含临时空间）')
        except (OSError, ValueError, RuntimeError) as error:
            self.space.set(str(error))

    def close(self):
        if self.busy:
            if self.action == 'open':
                messagebox.showinfo('正在运行', '请先关闭奇波助手主窗口。', parent=self.root)
                return
            if messagebox.askyesno('取消并关闭', '当前操作还没完成。要取消并关闭吗？', parent=self.root):
                self.cancel_job()
            return
        self.root.destroy()

    def _set_busy_controls(self, busy):
        idle = 'disabled' if busy else 'normal'
        for widget in (self.install, self.test, self.browse, self.entry):
            widget.configure(state=idle)
        for widget in (self.sources, self.devices):
            widget.configure(state='disabled' if busy else 'readonly')
        work = busy and self.action != 'open'
        self.pause.configure(state='normal' if work else 'disabled')
        self.cancel.configure(state='normal' if work else 'disabled')
        if not busy:
            self.pause.configure(text='暂停')
            self.open.configure(state='normal' if self.ready else 'disabled')

    def toggle_pause(self):
        if not self.job or not self.busy or self.action == 'open':
            return
        if self.job.paused():
            self.job.resume()
            self.pause.configure(text='暂停')
            self._set_status('已继续。')
        else:
            self.job.pause()
            self.pause.configure(text='继续')
            self._set_status('已暂停。下载会马上停住；如果正在安装组件，会在这一步结束后暂停。')

    def cancel_job(self):
        if self.job and self.busy and self.action != 'open':
            self._set_status('正在取消…')
            self.job.cancel()

    def start(self, action):
        if self.busy:
            return
        self.busy = True
        self.action = action
        self.job = bootstrap.Job()
        self._set_busy_controls(True)
        self._set_status({'check': '正在检查是否已经安装…', 'install': '正在安装运行环境…',
                          'open': '奇波助手运行中'}[action])
        if action != 'open':
            self.progress['value'] = 0
            self.percent.set('0%')
        if action == 'open':
            self.root.withdraw()
        args = (action, Path(self.path.get()), self.device.get(), self.source.get(), self.job)
        threading.Thread(target=self.work, args=args, daemon=True).start()
        self.root.after(100, self.poll)

    def work(self, action, path, device, source, job):
        def log(line):
            self.events.put(('log', line))

        def progress(value, message):
            self.events.put(('progress', (value, message)))

        try:
            bootstrap.check_target(path, device)
            if action == 'install':
                runtime = bootstrap.install(path, device, source, log, job, progress)
            else:
                runtime = bootstrap.installed(path, device)
                if not runtime:
                    self.events.put(('done', (None, '还没有安装好。请先点击“安装运行环境”，或换一个已经装过的文件夹。')))
                    return
                if action == 'open' and runtime == self.ready:
                    # Keep the one-file EXE (and its extracted scripts) alive until exit.
                    bootstrap.run(runtime, device, ['desktop.py'])
                else:
                    progress(20, '正在检查文字识别…')
                    bootstrap.check_ocr(runtime, device, log, job, progress)
            user_data.write_json(bootstrap.SETTINGS, {'path': str(path), 'device': device, 'source': source})
            self.events.put(('done', (runtime, '安装检查已通过，可以打开奇波助手。')))
        except bootstrap.Cancelled:
            self.events.put(('cancelled', None))
        except Exception as error:
            log(str(error))
            try:
                user_data.write_bytes(user_data.USER_DIR / 'launcher-error.log',
                                      traceback.format_exc().encode('utf-8'))
            except OSError:
                pass
            self.events.put(('done', (None, '操作失败。请检查日志后重试，或更换文件夹、下载来源和运行方式。')))

    def _append_log(self, text, ok=False):
        success = ok or text.startswith('文字识别检查通过')
        self.log.configure(state='normal')
        self.log.insert('end', text + '\n', 'ok' if success else ())
        self.log.see('end')
        self.log.configure(state='disabled')

    def poll(self):
        while not self.events.empty():
            kind, value = self.events.get_nowait()
            if kind == 'log':
                self._append_log(value)
                continue
            if kind == 'progress':
                percent, message = value
                self.progress['value'] = percent
                self.percent.set(f'{percent:.0f}%')
                if not (self.job and self.job.paused()):
                    self._set_status(message)
                continue
            if kind == 'cancelled':
                self.ready = None
                message = '已取消。已经下载好的文件还在，可以再次安装或检查。'
            else:
                self.ready, message = value
            self.busy = False
            self.action = None
            self.job = None
            if self.ready:
                self.progress['value'] = 100
                self.percent.set('100%')
                self._append_log(message, ok=True)
            elif kind == 'cancelled':
                self.progress['value'] = 0
                self.percent.set('0%')
            self._set_status(message)
            self._set_busy_controls(False)
            self.root.deiconify()
            return
        self.root.after(100, self.poll)


def main():
    if platform.system() == 'Windows':
        ctypes.windll.user32.SetProcessDPIAware()
    if not elevate.ensure_admin():
        return
    root = tk.Tk()
    try:
        initialize_user_data()
    except (OSError, ValueError) as error:
        messagebox.showerror('无法迁移用户数据', f'{error}\n旧文件未改动，请检查后重试。', parent=root)
        root.destroy()
        return
    Launcher(root)
    root.mainloop()


if __name__ == '__main__':
    main()
