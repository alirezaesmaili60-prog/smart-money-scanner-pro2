"""Local desktop launcher. GUI imports are optional until main() is called."""
from __future__ import annotations

from dataclasses import replace
import errno
import math
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
from urllib.request import ProxyHandler,build_opener
import webbrowser

from filelock import FileLock,Timeout

from config import ROOT,Settings


def port_in_use(port):
    """Probe bind availability without connecting to a possibly filtered port.

    Release immediately; child startup still detects a later bind race.
    """
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as probe:
            if os.name=="nt":
                probe.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            probe.bind(("127.0.0.1",port))
        return False
    except OSError as exc:
        code=getattr(exc,"winerror",None) or exc.errno
        if code in {errno.EADDRINUSE,10048}:
            return True
        code=code or type(exc).__name__
        raise RuntimeError(f"بررسی پورت محلی ممکن نشد (کد {code})؛ این پیام را برای بررسی ارسال کنید.") from exc


def dashboard_healthy(port):
    try:
        opener=build_opener(ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/_stcore/health",timeout=.4) as response:
            return response.status==200 and response.read(64).strip()==b"ok"
    except OSError:
        return False


class LocalLauncher:
    """Nonblocking lifecycle; stop only processes created by this instance."""
    def __init__(self,*,root=ROOT,settings=None,python=None,port=8501,popen=None,
                 busy_check=None,health_check=None,clock=None):
        self.root=Path(root).resolve()
        self.settings=settings or Settings.from_env()
        self.python=python or sys.executable
        self.port=port
        self.popen=popen or subprocess.Popen
        self.busy_check=busy_check or port_in_use
        self.health_check=health_check or dashboard_healthy
        self.clock=clock or time.monotonic
        self.engine=self.dashboard=None
        self._logs=[]
        self._lock=None
        self.state="idle"
        self.error=None
        self._deadline=0

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"

    @property
    def log_folder(self):
        return self.root/".runtime"

    def start(self,*,live=True,clock_source="provider",entry_order_tomans=None):
        if self.state not in {"idle","error"}:
            raise RuntimeError("برنامه از قبل در حال اجرا یا توقف است.")
        if clock_source not in {"local","provider"}:
            raise ValueError("Invalid clock source")
        if entry_order_tomans is not None and (isinstance(entry_order_tomans,bool)
                or not isinstance(entry_order_tomans,(int,float)) or not math.isfinite(entry_order_tomans) or entry_order_tomans<=0):
            raise ValueError("مبلغ سفارش مرجع باید عدد مثبت و محدود باشد.")
        self.error=None
        try:
            self.log_folder.mkdir(parents=True,exist_ok=True)
            self._lock=FileLock(str(self.log_folder/"launcher.lock"))
            self._lock.acquire(timeout=0)
            if self.busy_check(self.port):
                raise RuntimeError("پورت ۸۵۰۱ اشغال است؛ داشبورد قبلی را در پنجره خودش با Ctrl+C متوقف کنید.")
            settings=self.settings
            if not live and "TSE_DATABASE_PATH" not in os.environ:
                settings=replace(settings,database_path=self.root/"tse_smart_money_demo.db")
            settings.database_path.parent.mkdir(parents=True,exist_ok=True)
            try:
                with FileLock(str(settings.database_path)+".engine.lock",timeout=0):
                    pass
            except Timeout as exc:
                raise RuntimeError("موتور دیگری روی این پایگاه داده فعال است؛ ابتدا همان موتور را متوقف کنید.") from exc
            mode=["--live","--ack-local"] if live else ["--demo"]
            engine=[self.python,str(self.root/"app.py"),*mode,"--clock-source",clock_source]
            dashboard=[self.python,"-m","streamlit","run",str(self.root/"dashboard.py"),
                       "--server.address","127.0.0.1","--server.port",str(self.port),
                       "--server.headless","true","--browser.gatherUsageStats","false"]
            for role,command in (("engine",engine),("dashboard",dashboard)):
                log=(self.log_folder/f"launcher_{role}.log").open("ab",buffering=0)
                self._logs.append(log)
                kwargs={"cwd":str(self.root),"stdout":log,"stderr":subprocess.STDOUT,"stdin":subprocess.DEVNULL}
                if entry_order_tomans is not None:
                    kwargs["env"]=dict(os.environ,TSE_ENTRY_ORDER_TOMANS=str(entry_order_tomans))
                if os.name=="nt":kwargs["creationflags"]=subprocess.CREATE_NEW_PROCESS_GROUP
                process=self.popen(command,**kwargs)
                setattr(self,role,process)
            self._deadline=self.clock()+45
            self.state="starting"
        except Exception as exc:
            self.error=str(exc) if isinstance(exc,(RuntimeError,ValueError)) else "راه‌اندازی ناموفق بود؛ گزارش اجرا را بررسی کنید."
            self.stop()
            if self.state=="idle":self.state="error"
            raise RuntimeError(self.error) from exc

    def _finish(self):
        self.engine=self.dashboard=None
        for handle in self._logs:handle.close()
        self._logs.clear()
        if self._lock:
            self._lock.release()
            self._lock=None
        self.state="error" if self.error else "idle"

    def stop(self):
        if self.state=="stopping":return
        processes=[p for p in (self.engine,self.dashboard) if p is not None and p.poll() is None]
        if not processes:
            self._finish()
            return
        for process in processes:
            try:
                if os.name=="nt":process.send_signal(signal.CTRL_BREAK_EVENT)
                else:process.terminate()
            except (OSError,ProcessLookupError):
                try:process.terminate()
                except OSError:pass
        self.state="stopping"
        self._deadline=self.clock()+15

    def poll(self):
        if self.state in {"starting","running"}:
            if any(p is None or p.poll() is not None for p in (self.engine,self.dashboard)):
                self.error="یکی از فرایندها متوقف شد؛ فایل‌های گزارش اجرا را بررسی کنید."
                self.stop()
            elif self.state=="starting":
                if self.health_check(self.port):self.state="running"
                elif self.clock()>=self._deadline:
                    self.error="داشبورد در زمان مقرر آماده نشد؛ گزارش اجرا را بررسی کنید."
                    self.stop()
        if self.state=="stopping":
            processes=[p for p in (self.engine,self.dashboard) if p is not None and p.poll() is None]
            if not processes:self._finish()
            elif self.clock()>=self._deadline:
                for process in processes:
                    try:process.kill()
                    except OSError:pass
                # Reap on subsequent GUI polls; do not block the UI thread.
        return self.state


def main():
    import tkinter as tk
    from tkinter import ttk,messagebox

    manager=LocalLauncher()
    root=tk.Tk()
    root.title("راه‌انداز محلی پایش ورود پول")
    root.geometry("660x450")
    root.minsize(600,430)
    frame=ttk.Frame(root,padding=20)
    frame.pack(fill="both",expand=True)
    ttk.Label(frame,text="پایش محلی ورود پول حقیقی",font=("Segoe UI",16)).pack(anchor="e",pady=(0,8))
    ttk.Label(frame,text="تمام دریافت و پردازش روی همین رایانه انجام می‌شود.",wraplength=550).pack(anchor="e")
    live=tk.BooleanVar(value=True)
    provider=tk.BooleanVar(value=True)
    live_button=ttk.Checkbutton(frame,text="داده واقعی بازار (خاموش: حالت نمایشی)",variable=live)
    live_button.pack(anchor="e",pady=(14,4))
    clock_button=ttk.Checkbutton(frame,text="مرجع زمان منبع API برای کنترل تازگی داده",variable=provider)
    clock_button.pack(anchor="e",pady=4)
    budget=tk.StringVar(value=f"{manager.settings.entry_order_tomans:.0f}")
    budget_row=ttk.Frame(frame);budget_row.pack(fill="x",pady=(8,0))
    ttk.Label(budget_row,text="مبلغ سفارش مرجع برای سنجش نقدشوندگی (تومان)").pack(side="right")
    budget_entry=ttk.Entry(budget_row,textvariable=budget,width=18,justify="right")
    budget_entry.pack(side="right",padx=8)
    ttk.Label(frame,text="این عدد فقط فرض ارزیابی است؛ برنامه هیچ سفارشی ثبت نمی‌کند.").pack(anchor="e",pady=(4,0))
    status=tk.StringVar(value="برای اجرا دکمه شروع را بزنید.")
    ttk.Label(frame,textvariable=status,wraplength=550,justify="right").pack(anchor="e",pady=16)
    controls=ttk.Frame(frame);controls.pack(fill="x")
    closing=False
    opened=False

    def start():
        nonlocal opened
        opened=False
        try:
            amount=float(budget.get().replace(",","").replace("٬","").strip())
            manager.start(live=live.get(),clock_source="provider" if provider.get() else "local",entry_order_tomans=amount)
        except (RuntimeError,ValueError) as exc:
            messagebox.showerror("راه‌اندازی",str(exc) if isinstance(exc,RuntimeError) else "مبلغ سفارش مرجع را به تومان و به صورت عدد مثبت وارد کنید.")

    def stop():
        manager.error=None
        manager.stop()

    def close():
        nonlocal closing
        closing=True
        manager.stop()

    def logs():
        manager.log_folder.mkdir(parents=True,exist_ok=True)
        if os.name=="nt":os.startfile(manager.log_folder)
        else:webbrowser.open(manager.log_folder.as_uri())

    start_button=ttk.Button(controls,text="شروع",command=start);start_button.pack(side="right",padx=4)
    stop_button=ttk.Button(controls,text="توقف",command=stop);stop_button.pack(side="right",padx=4)
    ttk.Button(controls,text="بازکردن داشبورد",command=lambda:webbrowser.open(manager.url) if manager.state=="running" else None).pack(side="right",padx=4)
    ttk.Button(controls,text="گزارش اجرا",command=logs).pack(side="right",padx=4)
    ttk.Label(frame,text="بسته‌شدن این پنجره، موتور و داشبوردی را که همین راه‌انداز ساخته متوقف می‌کند.",wraplength=550).pack(anchor="e",pady=16)

    def tick():
        nonlocal opened
        state=manager.poll()
        messages={"idle":"متوقف است.","starting":"در حال راه‌اندازی...",
                  "running":"داشبورد آماده است؛ وضعیت دریافت بازار را داخل صفحه بررسی کنید.",
                  "stopping":"در حال توقف فرایندهای برنامه...","error":manager.error or "خطای اجرا"}
        status.set(messages[state])
        active=state in {"starting","running","stopping"}
        start_button.configure(state="disabled" if active or closing else "normal")
        live_button.configure(state="disabled" if active else "normal")
        clock_button.configure(state="disabled" if active else "normal")
        budget_entry.configure(state="disabled" if active else "normal")
        stop_button.configure(state="normal" if state in {"starting","running"} else "disabled")
        if state=="running" and not opened and not closing:
            webbrowser.open(manager.url);opened=True
        if closing and state in {"idle","error"}:
            root.destroy();return
        root.after(300,tick)

    root.protocol("WM_DELETE_WINDOW",close)
    root.after(100,tick)
    try:
        root.mainloop()
    finally:
        manager.stop()
        while manager.state=="stopping":
            manager.poll()
            time.sleep(.1)
    return 0


if __name__=="__main__":
    raise SystemExit(main())
