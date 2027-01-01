/* TeleSort for Windows: the icon near the clock.
   It starts the app in the background, opens its window, starts it again if it ever stops, and ends it with Exit.
   With a file portable.txt next to it, nothing is kept in Windows: the list lies in the folder Data beside the program folder. */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define _WIN32_WINNT 0x0A00
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <shellapi.h>
#include <shlobj.h>
#include <shlwapi.h>
#include <stdio.h>
#include <wchar.h>

#define NAME L"TeleSort"
#define WM_ICON (WM_APP + 1)
#define WM_OPEN (WM_APP + 2)
#define WM_QUIT_ALL (WM_APP + 3)
#define WM_FAIL (WM_APP + 4)
enum { M_OPEN = 1, M_START, M_LOCK, M_EXIT };
#define RUNKEY L"Software\\Microsoft\\Windows\\CurrentVersion\\Run"

static wchar_t here[MAX_PATH], exe[MAX_PATH], data[MAX_PATH];
static HWND win; static HANDLE child, job; static UINT again; static volatile LONG opening, quitting; static int fails, loose; static const wchar_t *CLASS = L"TeleSortTray", *RUNNAME = NAME;      /* loose: the portable version */ static ULONGLONG born;

static void join(wchar_t *o, const wchar_t *a, const wchar_t *b) { _snwprintf(o, MAX_PATH, L"%ls\\%ls", a, b); o[MAX_PATH - 1] = 0; }
static void say(const wchar_t *t) { MessageBoxW(NULL, t, NAME, MB_OK | MB_ICONINFORMATION | MB_SETFOREGROUND); }

static void icon(DWORD what, const wchar_t *note) {
    NOTIFYICONDATAW n = { sizeof n }; n.hWnd = win; n.uID = 1; n.uFlags = NIF_ICON | NIF_MESSAGE | NIF_TIP; n.uCallbackMessage = WM_ICON;
    n.hIcon = (HICON)LoadImageW(GetModuleHandleW(NULL), MAKEINTRESOURCEW(1), IMAGE_ICON, GetSystemMetrics(SM_CXSMICON), GetSystemMetrics(SM_CYSMICON), LR_SHARED); wcscpy(n.szTip, NAME);
    if (note) { n.uFlags |= NIF_INFO; wcsncpy(n.szInfo, note, 255); wcscpy(n.szInfoTitle, NAME); n.dwInfoFlags = NIIF_USER; }
    Shell_NotifyIconW(what, &n);
}

static HANDLE run(const wchar_t *more) {
    wchar_t py[MAX_PATH], app[MAX_PATH], cmd[2 * MAX_PATH + 64], cwd[MAX_PATH]; join(py, here, L"runtime\\pythonw.exe"); join(app, here, L"app\\main.py"); join(cwd, here, L"app");
    _snwprintf(cmd, 2 * MAX_PATH + 64, L"\"%ls\" \"%ls\"%ls", py, app, more);
    STARTUPINFOW s = { sizeof s }; PROCESS_INFORMATION p;
    if (!CreateProcessW(py, cmd, NULL, NULL, FALSE, CREATE_NO_WINDOW | CREATE_SUSPENDED, NULL, cwd, &s, &p)) return NULL;
    if (job) AssignProcessToJobObject(job, p.hProcess);
    ResumeThread(p.hThread); CloseHandle(p.hThread); return p.hProcess;
}

static void start(void) { wchar_t f[MAX_PATH]; join(f, data, L"port.txt"); DeleteFileW(f); join(f, data, L"stop"); DeleteFileW(f); child = run(L""); born = GetTickCount64(); if (!child) PostMessageW(win, WM_FAIL, 0, 0); }

static void stop(void) {                 /* asks nicely first, so a download or a copy ends in good order */
    if (!child) return;
    wchar_t f[MAX_PATH]; join(f, data, L"stop"); HANDLE h = CreateFileW(f, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, 0, NULL); if (h != INVALID_HANDLE_VALUE) CloseHandle(h);
    if (WaitForSingleObject(child, 15000) != WAIT_OBJECT_0) TerminateProcess(child, 1);
    CloseHandle(child); child = NULL; DeleteFileW(f);
}

static int port(void) {
    wchar_t f[MAX_PATH]; char b[16] = {0}; DWORD n = 0; join(f, data, L"port.txt");
    HANDLE h = CreateFileW(f, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, OPEN_EXISTING, 0, NULL); if (h == INVALID_HANDLE_VALUE) return 0;
    ReadFile(h, b, 15, &n, NULL); CloseHandle(h); int p = atoi(b); return p > 0 && p < 65536 ? p : 0;
}
static int answers(int p) {
    SOCKET s = socket(AF_INET, SOCK_STREAM, 0); if (s == INVALID_SOCKET) return 0;
    struct sockaddr_in a = {0}; a.sin_family = AF_INET; a.sin_port = htons((u_short)p); a.sin_addr.s_addr = htonl(INADDR_LOOPBACK); int ok = connect(s, (struct sockaddr *)&a, sizeof a) == 0; closesocket(s); return ok;
}

static int path_of(const wchar_t *name, wchar_t *out) {
    wchar_t k[200]; _snwprintf(k, 200, L"Software\\Microsoft\\Windows\\CurrentVersion\\App Paths\\%ls", name);
    HKEY roots[2] = { HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE };
    for (int i = 0; i < 2; i++) { DWORD n = MAX_PATH * sizeof(wchar_t); if (RegGetValueW(roots[i], k, NULL, RRF_RT_REG_SZ, NULL, out, &n) == ERROR_SUCCESS) { PathUnquoteSpacesW(out); if (GetFileAttributesW(out) != INVALID_FILE_ATTRIBUTES) return 1; } }
    return 0;
}

static DWORD WINAPI open_window(void *x) {      /* the window is a page of Edge or Chrome without the address bar */
    (void)x; int p = 0; for (int i = 0; i < 240 && !quitting; i++) { p = port(); if (p && answers(p)) break; p = 0; Sleep(250); }
    if (p) {
        wchar_t url[64], br[MAX_PATH], id[100] = L"", cmd[MAX_PATH + 100]; DWORD n = sizeof id; _snwprintf(url, 64, L"http://localhost:%d/", p);
        RegGetValueW(HKEY_CURRENT_USER, L"Software\\Microsoft\\Windows\\Shell\\Associations\\UrlAssociations\\https\\UserChoice", L"ProgId", RRF_RT_REG_SZ, NULL, id, &n);
        int chrome = wcsncmp(id, L"Chrome", 6) == 0;
        if (path_of(chrome ? L"chrome.exe" : L"msedge.exe", br) || path_of(chrome ? L"msedge.exe" : L"chrome.exe", br)) {
            STARTUPINFOW s = { sizeof s }; PROCESS_INFORMATION q; _snwprintf(cmd, MAX_PATH + 100, L"\"%ls\" --app=%ls", br, url);
            if (CreateProcessW(br, cmd, NULL, NULL, FALSE, 0, NULL, NULL, &s, &q)) { CloseHandle(q.hThread); CloseHandle(q.hProcess); } else ShellExecuteW(NULL, L"open", url, NULL, NULL, SW_SHOWNORMAL);
        } else ShellExecuteW(NULL, L"open", url, NULL, NULL, SW_SHOWNORMAL);
    } else if (!quitting) PostMessageW(win, WM_FAIL, 1, 0);
    InterlockedExchange(&opening, 0); return 0;
}
static void open_(void) { if (InterlockedExchange(&opening, 1) == 0) { AllowSetForegroundWindow(ASFW_ANY); HANDLE t = CreateThread(NULL, 0, open_window, NULL, 0, NULL); if (t) CloseHandle(t); else opening = 0; } }

static int starts(void) { wchar_t b[2 * MAX_PATH]; DWORD n = sizeof b; return RegGetValueW(HKEY_CURRENT_USER, RUNKEY, RUNNAME, RRF_RT_REG_SZ, NULL, b, &n) == ERROR_SUCCESS; }
static void set_starts(int on) {
    HKEY k; if (RegCreateKeyExW(HKEY_CURRENT_USER, RUNKEY, 0, NULL, 0, KEY_SET_VALUE, NULL, &k, NULL) != ERROR_SUCCESS) return;
    if (on) { wchar_t v[MAX_PATH + 20]; _snwprintf(v, MAX_PATH + 20, L"\"%ls\" --background", exe); RegSetValueExW(k, RUNNAME, 0, REG_SZ, (BYTE *)v, (DWORD)((wcslen(v) + 1) * sizeof(wchar_t))); } else RegDeleteValueW(k, RUNNAME);
    RegCloseKey(k);
}

static void menu(void) {
    HMENU m = CreatePopupMenu(); POINT p; GetCursorPos(&p);
    AppendMenuW(m, MF_STRING, M_OPEN, L"Open TeleSort"); AppendMenuW(m, MF_SEPARATOR, 0, NULL); AppendMenuW(m, MF_STRING | (starts() ? MF_CHECKED : 0), M_START, L"Start with Windows"); AppendMenuW(m, MF_STRING, M_LOCK, L"Remove lock password..."); AppendMenuW(m, MF_SEPARATOR, 0, NULL); AppendMenuW(m, MF_STRING, M_EXIT, L"Exit");
    SetMenuDefaultItem(m, M_OPEN, FALSE); SetForegroundWindow(win); TrackPopupMenu(m, TPM_RIGHTBUTTON | TPM_BOTTOMALIGN, p.x, p.y, 0, win, NULL); PostMessageW(win, WM_NULL, 0, 0); DestroyMenu(m);
}

static LRESULT CALLBACK proc(HWND h, UINT m, WPARAM w, LPARAM l) {
    if (m == again && again) { icon(NIM_ADD, NULL); return 0; }      /* the taskbar was started again */
    switch (m) {
    case WM_ICON: if (l == WM_LBUTTONUP || l == NIN_BALLOONUSERCLICK) open_(); else if (l == WM_RBUTTONUP || l == WM_CONTEXTMENU) menu(); return 0;
    case WM_OPEN: open_(); return 0;
    case WM_COMMAND:
        if (LOWORD(w) == M_OPEN) open_();
        else if (LOWORD(w) == M_START) set_starts(!starts());
        else if (LOWORD(w) == M_LOCK) {
            if (MessageBoxW(h, L"Remove the password for Lock on this computer?\n\nYour list, sign-in and files stay. You can choose a new password in Settings.", NAME, MB_YESNO | MB_ICONQUESTION | MB_SETFOREGROUND) == IDYES) {
                HANDLE p = run(L" nolock"); if (p) { WaitForSingleObject(p, 20000); CloseHandle(p); } open_(); }
        } else if (LOWORD(w) == M_EXIT) DestroyWindow(h);
        return 0;
    case WM_QUIT_ALL: DestroyWindow(h); return 0;
    case WM_FAIL: say(w ? L"TeleSort did not start in a minute. Right-click its icon near the clock, choose Exit, and open it again. If it happens again, the reason is in the file messages.txt, in the folder that opens now." : L"A part of TeleSort is missing. Please install it again. Your list stays."); if (w) ShellExecuteW(NULL, L"open", data, NULL, NULL, SW_SHOWNORMAL); return 0;
    case WM_TIMER:
        if (child && WaitForSingleObject(child, 0) == WAIT_OBJECT_0) {      /* it stopped by itself: start again, but not without end */
            CloseHandle(child); child = NULL; fails = GetTickCount64() - born > 120000 ? 1 : fails + 1;
            if (fails <= 5) start(); else { KillTimer(h, 1); PostMessageW(h, WM_FAIL, 1, 0); }
        }
        return 0;
    case WM_QUERYENDSESSION: return TRUE;
    case WM_ENDSESSION: if (w) { quitting = 1; stop(); } return 0;      /* Windows is closing */
    case WM_DESTROY: quitting = 1; KillTimer(h, 1); icon(NIM_DELETE, NULL); stop(); PostQuitMessage(0); return 0;
    }
    return DefWindowProcW(h, m, w, l);
}

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, PWSTR args, int show) {
    (void)prev; (void)show; int quiet = wcsstr(args, L"--background") != NULL, quit = wcsstr(args, L"--quit") != NULL; WSADATA ws; WSAStartup(MAKEWORD(2, 2), &ws);
    GetModuleFileNameW(NULL, exe, MAX_PATH); wcscpy(here, exe); *wcsrchr(here, L'\\') = 0;
    wchar_t f[MAX_PATH]; join(f, here, L"portable.txt"); loose = GetFileAttributesW(f) != INVALID_FILE_ATTRIBUTES; if (loose) { CLASS = L"TeleSortTrayPortable"; RUNNAME = L"TeleSort Portable"; }
    HANDLE one = CreateMutexW(NULL, FALSE, loose ? L"Local\\TeleSortAppPortable" : L"Local\\TeleSortApp"); int second = GetLastError() == ERROR_ALREADY_EXISTS;
    if (second || quit) {
        HWND o = NULL; for (int i = 0; i < 20 && second && !(o = FindWindowW(CLASS, NULL)); i++) Sleep(150);
        if (o && quit) { DWORD pid = 0; GetWindowThreadProcessId(o, &pid); HANDLE p = OpenProcess(SYNCHRONIZE, FALSE, pid); PostMessageW(o, WM_QUIT_ALL, 0, 0); if (p) { WaitForSingleObject(p, 25000); CloseHandle(p); } }
        else if (o && !quiet) { AllowSetForegroundWindow(ASFW_ANY); PostMessageW(o, WM_OPEN, 0, 0); }
        if (one) CloseHandle(one); return 0;
    }
    wchar_t *base = NULL; if (loose) { wcscpy(f, here); wchar_t *up = wcsrchr(f, L'\\'); if (up) *up = 0; join(data, f, L"Data"); } else if (GetEnvironmentVariableW(L"TD_DATA", data, MAX_PATH) == 0) { if (SHGetKnownFolderPath(&FOLDERID_LocalAppData, 0, NULL, &base) != S_OK) { say(L"Your Windows user folder was not found."); return 1; } join(data, base, NAME); CoTaskMemFree(base); }
    SHCreateDirectoryExW(NULL, data, NULL); join(f, data, L"list.db"); int first = GetFileAttributesW(f) == INVALID_FILE_ATTRIBUTES;
    SetEnvironmentVariableW(L"DATA", data); SetEnvironmentVariableW(L"TD_EXE", exe); SetEnvironmentVariableW(L"TD_RUN", RUNNAME); SetEnvironmentVariableW(L"PYTHONUTF8", L"1"); SetEnvironmentVariableW(L"PYTHONDONTWRITEBYTECODE", L"1");
    job = CreateJobObjectW(NULL, NULL); if (job) { JOBOBJECT_EXTENDED_LIMIT_INFORMATION j = {0}; j.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK; SetInformationJobObject(job, JobObjectExtendedLimitInformation, &j, sizeof j); }
    WNDCLASSW c = {0}; c.lpfnWndProc = proc; c.hInstance = inst; c.lpszClassName = CLASS; c.hIcon = LoadIconW(inst, MAKEINTRESOURCEW(1)); RegisterClassW(&c);
    again = RegisterWindowMessageW(L"TaskbarCreated"); win = CreateWindowExW(WS_EX_TOOLWINDOW, CLASS, NAME, WS_POPUP, 0, 0, 0, 0, NULL, NULL, inst, NULL);
    icon(NIM_ADD, first ? L"It runs here, near the clock, also when its window is closed. Right-click the icon to exit." : NULL);
    start(); SetTimer(win, 1, 2000, NULL); if (!quiet) open_();
    MSG m; while (GetMessageW(&m, NULL, 0, 0) > 0) { TranslateMessage(&m); DispatchMessageW(&m); }
    if (job) CloseHandle(job); if (one) CloseHandle(one); return 0;
}
