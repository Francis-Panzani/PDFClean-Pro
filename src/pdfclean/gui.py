"""Interface graphique de réduction des espaces dans un PDF."""

from __future__ import annotations

import ctypes
import json
import subprocess
import os
import sys
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from pdfclean.pdf.document import PDFDocument
from pdfclean.space.space_engine import SpaceEngine


def default_output(source: Path) -> Path:
    return source.with_name(f"{source.stem}_spaceless.pdf")


def process_pdf(source: Path, output: Path, progress=None) -> None:
    if source.resolve() == output.resolve():
        raise ValueError("La sortie doit être différente du PDF source.")
    with PDFDocument(source) as document:
        def report(page):
            if progress is not None:
                progress(page, document.page_count)
        SpaceEngine().apply(document, output, progress=report)


class PDFCleanApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.busy = False
        self.process = None
        self.job = None
        self.results: Queue[tuple[Path, Exception | None]] = Queue()
        self.source = tk.StringVar()
        self.output = tk.StringVar()
        self.status = tk.StringVar(value="Sélectionnez le PDF à traiter.")
        root.title("PDFClean Pro — Réduction des espaces")
        root.minsize(660, 300)
        root.protocol("WM_DELETE_WINDOW", self.close)
        frame = ttk.Frame(root, padding=24)
        frame.grid(sticky="nsew")
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        ttk.Label(frame, text="PDFClean Pro", font=("Segoe UI", 20, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 6)
        )
        ttk.Label(frame, text="Réduire les espaces blancs du document PDF").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(0, 20)
        )
        ttk.Label(frame, text="PDF à traiter").grid(row=2, column=0, sticky="w")
        self.source_entry = ttk.Entry(frame, textvariable=self.source, state="readonly")
        self.source_entry.grid(row=3, column=0, sticky="ew", pady=(4, 12))
        self.choose_button = ttk.Button(frame, text="Parcourir…", command=self.choose_source)
        self.choose_button.grid(row=3, column=1, padx=(12, 0), pady=(4, 12))
        ttk.Label(frame, text="PDF de sortie").grid(row=4, column=0, sticky="w")
        self.output_entry = ttk.Entry(frame, textvariable=self.output)
        self.output_entry.grid(row=5, column=0, sticky="ew", pady=(4, 16))
        self.output_button = ttk.Button(frame, text="Parcourir…", command=self.choose_output)
        self.output_button.grid(row=5, column=1, padx=(12, 0), pady=(4, 16))
        self.run_button = ttk.Button(frame, text="Traiter le PDF", command=self.start)
        self.run_button.grid(row=6, column=0, sticky="w")
        ttk.Label(frame, textvariable=self.status, wraplength=600).grid(
            row=8, column=0, columnspan=2, sticky="w", pady=(16, 0)
        )
        root.after(100, self.poll)

    def choose_source(self) -> None:
        selected = filedialog.askopenfilename(
            parent=self.root, title="Choisir le PDF à traiter",
            filetypes=[("Documents PDF", "*.pdf")],
        )
        if selected:
            self.source.set(selected)
            self.output.set(str(default_output(Path(selected))))
            self.status.set("Prêt à traiter le PDF.")

    def choose_output(self) -> None:
        current = Path(self.output.get()) if self.output.get() else None
        selected = filedialog.asksaveasfilename(
            parent=self.root, title="Choisir le PDF de sortie",
            initialdir=str(current.parent) if current else None,
            initialfile=current.name if current else None,
            defaultextension=".pdf", filetypes=[("Documents PDF", "*.pdf")],
            confirmoverwrite=False,
        )
        if selected:
            self.output.set(selected)

    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        for widget in (self.choose_button, self.output_button, self.output_entry, self.run_button):
            widget.configure(state=state)

    def start(self) -> None:
        if self.busy:
            return
        source = Path(self.source.get())
        output = Path(self.output.get().strip())
        if not self.source.get() or not source.is_file() or source.suffix.lower() != ".pdf":
            messagebox.showerror("PDF source", "Sélectionnez un fichier PDF existant.", parent=self.root)
            return
        if not self.output.get().strip() or output.suffix.lower() != ".pdf" or not output.parent.is_dir() or output.is_dir():
            messagebox.showerror("PDF de sortie", "Indiquez un fichier .pdf dans un dossier existant.", parent=self.root)
            return
        if source.resolve() == output.resolve():
            messagebox.showerror("PDF de sortie", "La sortie doit être différente du PDF source.", parent=self.root)
            return
        if output.exists() and not messagebox.askyesno(
            "Remplacer le fichier ?", f"Le fichier existe déjà :\n{output}\n\nLe remplacer ?", parent=self.root
        ):
            return
        self.set_busy(True)
        self.status.set("Analyse du PDF…")
        env = os.environ.copy()
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1]) + os.pathsep + env.get("PYTHONPATH", "")
        try:
            self.process = subprocess.Popen(
                [sys.executable, "-B", "-m", "pdfclean.gui", "--worker", str(source), str(output)],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", env=env,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            if os.name == "nt":
                kernel = windows_kernel()
                self.job = kernel.CreateJobObjectW(None, None)
                if not self.job or not kernel.AssignProcessToJobObject(self.job, int(self.process._handle)):
                    raise ctypes.WinError(ctypes.get_last_error())
        except Exception as exc:
            self.stop_process()
            self.set_busy(False)
            messagebox.showerror("Erreur de lancement", str(exc), parent=self.root)
            return
        Thread(target=self.worker, args=(self.process, output), daemon=True).start()

    def worker(self, process, output: Path) -> None:
        errors = []
        for line in process.stdout:
            try:
                event = json.loads(line)
            except ValueError:
                errors.append(line.strip())
            else:
                self.results.put(("progress", event))
        code = process.wait()
        error = RuntimeError("\n".join(errors) or f"Arrêt du traitement (code {code}).") if code else None
        self.results.put((output, error))

    def poll(self) -> None:
        while True:
            try:
                output, error = self.results.get_nowait()
            except Empty:
                break
            if output == "progress":
                page, total = error
                self.status.set(f"Page source {page}/{total}" if page is not None else "Enregistrement du PDF…")
                continue
            self.release_job()
            self.process = None
            self.set_busy(False)
            if error is not None:
                self.status.set("Le traitement a échoué.")
                messagebox.showerror("Erreur de traitement", str(error), parent=self.root)
            else:
                self.status.set(f"Terminé : {output}")
                messagebox.showinfo("Traitement terminé", f"PDF enregistré :\n{output}", parent=self.root)
        self.root.after(100, self.poll)

    def release_job(self) -> None:
        if self.job:
            windows_kernel().CloseHandle(self.job)
            self.job = None

    def stop_process(self) -> None:
        if self.job:
            windows_kernel().TerminateJobObject(self.job, 1)
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
            self.process.wait(timeout=5)
            self.process = None
        self.release_job()

    def close(self) -> None:
        self.stop_process()
        self.root.destroy()


def windows_kernel():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    kernel.CreateJobObjectW.restype = ctypes.c_void_p
    kernel.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    kernel.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    return kernel


def create_root() -> tk.Tk:
    # Certains environnements virtuels Windows ne retrouvent pas Tcl/Tk.
    tcl_root = Path(sys.base_prefix) / "tcl"
    for variable, folder, marker in (
        ("TCL_LIBRARY", "tcl8.6", "init.tcl"),
        ("TK_LIBRARY", "tk8.6", "tk.tcl"),
    ):
        library = tcl_root / folder
        if (library / marker).is_file():
            os.environ.setdefault(variable, str(library))
    return tk.Tk()


def main() -> None:
    root = create_root()
    PDFCleanApp(root)
    root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--worker":
        sys.stdout.reconfigure(encoding="utf-8")
        process_pdf(Path(sys.argv[2]), Path(sys.argv[3]),
                    lambda page, total: print(json.dumps([page, total]), flush=True))
    else:
        main()
