// One plain line per category: what it holds and what removing it costs.
// Every category the scanners report needs a line here
// (tests/python/test_category_lines.py). Removals go to the Trash.
const CATEGORY_INFO = {
  Preferences: "The app's saved settings. Removed, the app starts again with its defaults.",
  "Preferences (ByHost)":
    "Settings tied to this particular Mac. Removed, the app starts again with its defaults here.",
  Caches:
    "Temporary copies the app keeps to run faster. Removed, the app downloads or rebuilds them.",
  "Application Support":
    "Data the app stores for itself, which can include your own work. Removed, that data goes with it.",
  Containers:
    "The private folder of a sandboxed app, with its settings and files. Removed, anything saved inside goes too.",
  "Group Containers":
    "Data shared between apps from the same developer. Removed, the other apps lose it as well.",
  Logs: "Records of what the app did. Removed, you lose that history and the app writes new ones.",
  "Crash Reports": "Reports saved when the app crashed. Removed, you lose that history.",
  "Launch Agents":
    "Files that start a background task when you log in. Removed, the task no longer starts.",
  "System Launch Agents":
    "Files that start a background task for every user. Removed, the task no longer starts.",
  "System Launch Daemons":
    "Files that start a background service when the Mac boots. Removed, the service no longer starts.",
  "Privileged Helpers":
    "Helper programs that run with administrator rights. Removed, features that need them stop working.",
  "Saved Application State": "The windows the app reopens on next launch. Removed, it opens fresh.",
  "HTTP Storages":
    "Web data the app saved, such as cookies. Removed, you may need to sign in again.",
  "WebKit Data":
    "Web content the app saved for its built-in browser views. Removed, you may need to sign in again.",
  Cookies: "Sign-in and site cookies the app saved. Removed, you may need to sign in again.",
  "Application Scripts":
    "Scripts a sandboxed app is allowed to run. Removed, the features that use them stop working.",
  "Home Folder":
    "A hidden folder in your home folder, such as downloaded models or settings. Removed, the tool has to set it up or download it again, and your own files in it go too.",
  "Command-line Tools":
    "Terminal commands that point into the app. Removed, those commands no longer work.",
  "Web Shortcut": "A shortcut that opens a web page. Removed, only the shortcut goes.",
  Leftover: "A folder left behind by an uninstalled app. Removed, anything still inside goes too.",
  "Xcode DerivedData":
    "Build files Xcode recreates for your projects. Removed, the next build takes longer.",
  "npm Cache":
    "Downloaded npm packages kept for reuse. Removed, npm downloads them again when needed.",
  "Yarn Cache":
    "Downloaded Yarn packages kept for reuse. Removed, Yarn downloads them again when needed.",
  "pip Cache":
    "Downloaded Python packages kept for reuse. Removed, pip downloads them again when needed.",
  "Homebrew Downloads":
    "Installers and source archives Homebrew downloaded. Removed, Homebrew downloads them again if needed.",
};

function categoryInfo(category) {
  return CATEGORY_INFO[category] || "";
}

function categoryLabel(category) {
  return `<span class="file-category" title="${escHtml(categoryInfo(category))}">${escHtml(category)}</span>`;
}
