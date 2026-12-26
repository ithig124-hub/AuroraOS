export type User = {
  username: string;
  display_name: string;
  role: string;
};

export type AppStatus = {
  app: { name: string; version: string; site_name?: string };
  user: User;
  guest: { demo_mode: boolean };
  access: { login: boolean; https: boolean; bind: string };
};

export type MetricSample = {
  ts: string;
  cpu_pct: number;
  cpu_per_core: number[];
  mem_used: number;
  mem_total: number;
  mem_pct: number;
  swap_used: number | null;
  net_rx: number | null;
  net_tx: number | null;
  net_rx_total: number;
  net_tx_total: number;
  load1: number | null;
  temp_c: number | null;
  disk_used: number | null;
  disk_total: number | null;
  uptime_s: number;
  unavailable: string[];
};

export type StoragePlatform = {
  hostname: string;
  os_name: string;
  kernel: string;
  machine: string;
  linux: boolean;
  systemd: boolean;
  can_mount: boolean;
  helper_present: boolean;
  helper_enabled: boolean;
  temperature_sensor: boolean;
  utilities: Record<string, boolean>;
  limitations: string[];
};

/** Whether Aurora's own process can use a mounted drive, and why not. */
export type AccessInfo = {
  checked: boolean;
  read: boolean | null;
  write: boolean | null;
  reason: string;
  owner: string;
  mode: string;
  service_user: string;
  path: string;
};

export type Volume = {
  stable_id: string;
  name: string;
  display_name: string;
  device: string;
  parent: string;
  label: string;
  model: string;
  serial: string;
  fstype: string;
  fsver: string;
  size: number;
  used: number | null;
  free: number | null;
  percent: number | null;
  mountpoint: string | null;
  host_only_mount?: boolean;
  read_only: boolean;
  removable: boolean;
  hotplug: boolean;
  transport: string;
  system: boolean;
  state: string;
  identity_source: string;
  approved: boolean;
  auto_mount: boolean;
  role: string;
  label_override: string;
  warnings: string[];
  capabilities: { mount?: boolean; unmount?: boolean; adopt?: boolean; eject?: boolean; reason?: string };
  access?: Partial<AccessInfo> | null;
  demo: boolean;
  is_library?: boolean;
  mount_path?: string;
  auto_mount_choice?: boolean | null;
  health?: DriveHealth;
};

/** Read-only drive health. Unsupported USB bridges say so plainly. */
export type DriveHealth = {
  supported: boolean;
  passed: boolean | null;
  source: string;
  summary: string;
  reason?: string;
  temperature_c?: number | null;
  power_on_hours?: number | null;
  faults?: string[];
  checked?: boolean;
  checked_at?: string;
};

export type StorageSettings = {
  automount_enabled: boolean;
  auto_repair_enabled: boolean;
  allow_local_writes: boolean;
};

export type FilesystemSupport = {
  name: string;
  fstype: string;
  available: boolean;
  driver: string;
  note: string;
};

export type StorageEvent = {
  id: number;
  ts: string;
  stable_id: string;
  kind: string;
  severity: string;
  message: string;
  detail: string;
};

export type StorageCheck = {
  id: string;
  label: string;
  status: "ok" | "info" | "warn" | "error" | string;
  message: string;
  recommendation: string;
};

export type StorageDiagnostics = {
  ts: string;
  ok: boolean;
  checks: StorageCheck[];
  recommendations: string[];
  kernel_logs: { lines: string[]; source: string; reason?: string; total?: number };
  filesystem_support: FilesystemSupport[];
  config_backups: { name: string; path: string; size: number; modified: string }[];
  settings: StorageSettings;
  expected_drive: { expected: boolean; stable_id: string; label: string; reason: string };
  samba?: { service: string; active: boolean; shares_on_mount_root: string[]; note: string } | null;
  mount_root: string;
  data_dir: string;
};

export type StorageSummary = {
  count: number;
  approved: number;
  mounted: number;
  mounted_external?: number;
  library_drive?: string;
  read_only?: number;
  scope?: string;
  capacity: number | null;
  used: number | null;
  free: number | null;
  mount_root: string;
  mount_supported: boolean;
  mount_reason: string;
  demo_mode: boolean;
  settings?: StorageSettings;
  support?: FilesystemSupport[];
  expected_drive?: { expected: boolean; stable_id: string; label: string; reason: string };
  monitor?: { running: boolean; interval_seconds: number; known_drives: number; last_check_at: string; last_ok: boolean | null; last_problems: string[] } | null;
  volumes: Volume[];
  discovery?: {
    count: number;
    mass_storage_only: boolean;
    policy: string;
    scope_policy?: string;
    filtered_count?: number;
    filtered?: { kind: string; count: number; examples: string[] }[];
    groups: { kind: string; count: number; examples: string[] }[];
  };
  available?: boolean;
  reason?: string;
};

export type SystemSummary = {
  host: { name: string; os: string; kernel: string; machine: string; cpu_count: number; memory_total: number; uptime_s: number };
  metrics: { available: boolean; reason?: string; sample: MetricSample | null; sampled_at?: string };
  storage: StorageSummary;
  unread_notifications: number;
  active_jobs: Job[];
  recent_activity: { ts: string; actor: string; action: string; target: string; outcome: string }[];
  capabilities: { can_mount: boolean; systemd: boolean; temperature: boolean; helper_present: boolean; helper_enabled: boolean; demo_mode: boolean };
  sampled_at: string;
};

export type HistoryPoint = {
  ts: string;
  cpu_pct: number | null;
  mem_used: number | null;
  mem_total: number | null;
  net_rx: number | null;
  net_tx: number | null;
  temp_c: number | null;
  disk_used: number | null;
  disk_total: number | null;
};

export type Job = {
  id: string;
  kind: string;
  title: string;
  state: string;
  progress: number;
  message: string;
  created_at: string;
  updated_at?: string;
  error?: string;
  result?: Record<string, unknown> | null;
  cancellable?: boolean;
};

export type Root = {
  id: string;
  name: string;
  path: string;
  kind: string;
  read_only: boolean;
  note: string;
  capacity: { total: number; used: number; free: number } | null;
  access?: Partial<AccessInfo> | null;
  preferred?: boolean;
};

export type FileEntry = {
  name: string;
  path: string;
  is_dir: boolean;
  is_symlink: boolean;
  blocked: boolean;
  note: string;
  size: number | null;
  modified: string | null;
  kind: string;
  read_only: boolean;
  /** Only present on a recursive search hit: the folder holding the match. */
  folder?: string;
};

export type FileSearch = {
  root: Root;
  path: string;
  query: string;
  entries: FileEntry[];
  count: number;
  visited: number;
  truncated: boolean;
};

export type FileContentHit = { line: number; text: string };

/** A file whose contents matched a phrase, with the lines that matched. */
export type FileContentEntry = FileEntry & { matches: FileContentHit[] };

export type FileContentSearch = {
  root: Root;
  path: string;
  query: string;
  entries: FileContentEntry[];
  count: number;
  visited: number;
  read: number;
  bytes_read: number;
  skipped_large: number;
  skipped_binary: number;
  unreadable: number;
  truncated: boolean;
  caps: { file_bytes: number; files: number; bytes: number };
};

export type DuplicateFile = { path: string; name: string; folder: string; modified: string | null };

export type DuplicateGroup = {
  hash: string;
  size: number;
  wasted: number;
  files: DuplicateFile[];
};

export type DuplicateReport = {
  root: Root;
  path: string;
  min_bytes: number;
  groups: DuplicateGroup[];
  count: number;
  files: number;
  potential_waste: number;
  scanned: number;
  scanned_bytes: number;
  candidates: number;
  head_hashed: number;
  hashed: number;
  unreadable: number;
  truncated: boolean;
  caps: { files: number; candidates: number; hashes: number };
};

export type StorageGrowthPoint = {
  day: string;
  total: number | null;
  used: number | null;
  free: number | null;
};

export type StorageGrowthRoot = {
  root_id: string;
  name: string;
  points: StorageGrowthPoint[];
  latest: StorageGrowthPoint | null;
  growing: boolean;
  per_day: number | null;
  days_until_full: number | null;
  full_on: string | null;
  basis: string;
};

export type StorageGrowth = {
  days: number;
  since: string;
  today: string;
  recorded_today: boolean;
  count: number;
  roots: StorageGrowthRoot[];
  max_days: number;
};

export type FileInventory = {
  root: Root;
  path: string;
  bytes: number;
  files: number;
  largest: { path: string; size: number }[];
  folders: { name: string; bytes: number; files: number }[];
  truncated: boolean;
  unreadable: number;
};

export type FileListing = {
  root: Root;
  path: string;
  parent: string | null;
  entries: FileEntry[];
  total: number;
  page: number;
  per_page: number;
  pages: number;
};

export type TrashEntry = {
  id: string;
  name: string;
  original: string;
  deleted_at: string;
  size: number | null;
  is_dir: boolean;
};

export type Backup = {
  id: string;
  label: string;
  created_at: string;
  archive_path: string;
  size_bytes: number | null;
  state: string;
  roots: string[];
  destination_id: string;
  file_count: number | null;
  archive_sha256: string | null;
  verified_at: string | null;
  finished_at: string | null;
  error: string | null;
  exists: boolean;
  rehearsed_at: string | null;
  rehearsal_state: string;
  rehearsal_detail: string;
};

/** Result of actually extracting a sample of an archive. */
export type BackupRehearsal = {
  ok: boolean;
  id: string;
  checksum_ok: boolean | null;
  conforms: boolean;
  state: string;
  checked: number;
  total: number;
  bytes: number;
  detail: string;
  rehearsed_at: string;
  files: { path: string; bytes: number; expected: number | null; sha256: string; ok: boolean; detail: string }[];
};

export type BackupContents = {
  backup: { id: string; label: string; created_at: string; file_count: number | null; size_bytes: number | null; state: string };
  manifest: boolean;
  filter: string;
  total: number;
  matched: number;
  shown: number;
  truncated: boolean;
  bytes: number;
  folders: { name: string; files: number; bytes: number }[];
  entries: { path: string; size: number | null; mtime: number | null }[];
};

export type RetentionPreview = {
  keep: number;
  destinations: {
    id: string;
    name: string;
    path: string;
    keep: number;
    count: number;
    removable: { name: string; size: number }[];
    bytes: number;
  }[];
  removable: number;
  bytes: number;
  applied: boolean;
  removed?: number;
  freed?: number;
};

export type Destination = {
  id: string;
  name: string;
  path: string;
  kind: string;
  available: boolean;
  note: string;
  free?: number | null;
};

export type CatalogueApp = {
  id: string;
  name: string;
  tagline: string;
  category: string;
  package: string;
  unit: string;
  kind: string;
  min_ram_mb: number;
  min_disk_mb: number;
  weight: string;
  security: string;
  notes: string;
  docs: string;
  installed: boolean;
  installed_detail: string;
  installed_version: string;
  unit_state: string;
  running: boolean;
  checks: { name: string; ok: boolean; detail: string }[];
  installable: boolean;
  blocked_reason: string;
  actions: { install: boolean; remove: boolean; start: boolean; stop: boolean; restart: boolean };
  /** Present when the service serves its own web UI on a fixed port. */
  web_ui?: { port: number; path: string; label: string };
};

export type ServiceInfo = { unit: string; load: string; active: string; sub: string; description: string; aurora: boolean; app_id: string };
export type ProcessInfo = { pid: number; name: string; user: string; status: string; cpu_pct: number; rss: number; started: number };

export type Notification = {
  id: number;
  ts: string;
  level: "info" | "success" | "warning" | "error" | string;
  title: string;
  body: string;
  source: string;
  read_at: string | null;
};

export type AutomationRule = {
  id: string;
  name: string;
  kind: string;
  interval_min: number;
  enabled: boolean;
  config: Record<string, unknown>;
  created_at: string;
  last_run_at: string | null;
  last_outcome: string | null;
  last_detail?: string | null;
  due_at: string | null;
};

export type NaturePreferences = {
  theme: "dark" | "light" | "adaptive";
  /** Theme id: owns palette, photograph and default accent. */
  look: string;
  accent: string;
  wallpaper: string;
  wallpaper_custom: string;
  glass: number;
  blur: number;
  radius: number;
  motion: boolean;
  parallax: boolean;
  font_scale: number;
  sidebar: "expanded" | "compact";
  density: "comfortable" | "compact";
  clock_24h: boolean;
  screensaver: "off" | "clock" | "dim";
  /** Page ids in the left dock, in order. Chosen in Settings → Sidebar. */
  dock: string[];
};

export type Wallpaper = { name: string; size: number; added: string; url: string; thumb: string | null };

/** A page that another page refers to, or that refers to this one. */
export type NotebookRef = { id: string; title: string };

export type NotebookTemplate = {
  id: string;
  name: string;
  icon: string;
  description: string;
  tags: string[];
};

export type NotebookPage = {
  id: string;
  parent_id: string;
  title: string;
  body: string;
  icon: string;
  pinned: boolean;
  position: number;
  rev: number;
  /** Library-relative file this page was exported to, empty when it is behind. */
  source: string;
  tags: string[];
  created_at: string;
  updated_at: string;
  updated_by: string;
  deleted_at: string | null;
  excerpt: string;
  /** Pages this one links to with [[Title]]. */
  links?: NotebookRef[];
  /** [[Title]] references with no page behind them yet. */
  missing_links?: string[];
  /** Pages that link to this one. */
  backlinks?: NotebookRef[];
  path?: { id: string; title: string }[];
  children?: NotebookPage[];
};

export type NotebookSearchHit = {
  id: string;
  title: string;
  icon: string;
  tags: string[];
  updated_at: string;
  pinned: boolean;
  match: string;
};

/** One kept version of a page, without its full body. */
export type NotebookRevision = {
  rev: number;
  title: string;
  tags: string[];
  saved_at: string;
  saved_by: string;
  words: number;
  preview: string;
};

export type NotebookRevisions = {
  page_id: string;
  current_rev: number;
  count: number;
  items: NotebookRevision[];
  limit: number;
};

/** A kept version in full, read before it is restored. */
export type NotebookRevisionDetail = {
  rev: number;
  title: string;
  body: string;
  tags: string[];
  saved_at: string;
  saved_by: string;
};

export type NotebookTag = { tag: string; count: number };

/* ---------------- command centre ---------------- */

/** The five fixed areas. The server owns the list; this mirrors it for filters. */
export type CommandArea = {
  id: "school" | "engineering" | "personal" | "basketball" | "music" | string;
  label: string;
  note: string;
};

export type Milestone = {
  id: string;
  title: string;
  due_date: string | null;
  done_at: string | null;
  position: number;
  project_id?: string;
};

export type ProjectUpdate = { id: number; ts: string; body: string; actor: string };

export type CommandProject = {
  id: string;
  name: string;
  area: string;
  area_label: string;
  summary: string;
  status: string;
  status_label: string;
  progress: number;
  progress_source: "milestones" | "manual" | "status" | string;
  manual_progress: number;
  start_date: string | null;
  target_date: string | null;
  pinned: boolean;
  created_at: string;
  updated_at: string;
  milestones: Milestone[];
  milestone_count: number;
  milestones_done: number;
  updates: ProjectUpdate[];
  tasks: { total: number; open: number };
  next_milestone: Milestone | null;
  overdue: boolean;
  overdue_milestones: Milestone[];
};

export type CommandTask = {
  id: string;
  title: string;
  notes: string;
  area: string;
  area_label: string;
  project_id: string;
  project_name: string;
  priority: "low" | "normal" | "high" | string;
  due_date: string | null;
  done_at: string | null;
  open: boolean;
  overdue: boolean;
  due_today: boolean;
  created_at: string;
  updated_at: string;
};

export type CommandIdea = {
  id: string;
  title: string;
  body: string;
  area: string;
  area_label: string;
  tags: string[];
  status: string;
  status_label: string;
  project_id: string;
  project_name: string;
  created_at: string;
  updated_at: string;
};

export type TimelineEvent = {
  id: string;
  ts: string;
  kind: string;
  title: string;
  body: string;
  area: string;
  project_id: string;
  source: "manual" | "command" | string;
};

export type Reminder = {
  id: string;
  text: string;
  due_at: string;
  area: string;
  area_label: string;
  done_at: string | null;
  notified_at: string | null;
  done: boolean;
  overdue: boolean;
  created_at: string;
};

export type CommandOverview = {
  counts: {
    projects: number;
    active_projects: number;
    open_tasks: number;
    due_today: number;
    overdue_tasks: number;
    ideas: number;
    timeline: number;
    reminders_due: number;
  };
  projects_by_status: Record<string, number>;
  areas: (CommandArea & { projects: number; active_projects: number; open_tasks: number; ideas: number })[];
  focus: {
    id: string;
    title: string;
    area: string;
    area_label: string;
    priority: string;
    due_date: string | null;
    overdue: boolean;
    due_today: boolean;
    project_id: string;
    project_name: string;
  }[];
  projects: {
    id: string;
    name: string;
    area: string;
    area_label: string;
    status: string;
    status_label: string;
    progress: number;
    progress_source: string;
    target_date: string | null;
    overdue: boolean;
    open_tasks: number;
    milestones: number;
    milestones_done: number;
  }[];
  upcoming: { project_id: string; project: string; area: string; area_label: string; title: string; due_date: string | null }[];
  ideas: CommandIdea[];
  timeline: TimelineEvent[];
  reminders: Reminder[];
  attention: string[];
  raised_reminders: number;
  today: string;
  generated_at: string;
};

export type CommandRoom = {
  area: CommandArea;
  counts: {
    projects: number;
    active_projects: number;
    open_tasks: number;
    due_today: number;
    overdue: number;
    ideas: number;
    events: number;
    completed_recently: number;
  };
  projects: CommandProject[];
  tasks: CommandTask[];
  ideas: CommandIdea[];
  timeline: TimelineEvent[];
  today: string;
  generated_at: string;
};

export type SearchHit = {
  kind: string;
  id: string;
  title: string;
  detail: string;
  snippet: string;
  href: string;
  ts: string;
};

export type DiagnosticItem = { level: "ok" | "info" | "warn" | "danger" | string; title: string; detail: string; page: string };

export type Diagnostics = {
  items: DiagnosticItem[];
  summary: string;
  checked_at: string;
  sources: string[];
};

export type XanderAction = {
  id: string;
  kind: string;
  summary: string;
  payload: Record<string, unknown>;
  state: string;
  result: Record<string, unknown>;
  created_at: string;
  expires_at: string;
  decided_at: string | null;
  needs_confirmation: boolean;
};

export type CommandExtras = {
  areas: CommandArea[];
  project_statuses: { id: string; label: string }[];
  idea_statuses: { id: string; label: string }[];
  priorities: string[];
  timeline_kinds: string[];
  capture_kinds: string[];
};

export type NotebookOverview = {
  count: number;
  items: NotebookPage[];
  tree: NotebookPage[];
  tags: NotebookTag[];
  trash: NotebookPage[];
  templates: NotebookTemplate[];
  summary: {
    pages: number;
    pinned: number;
    trashed: number;
    words: number;
    tags: NotebookTag[];
    limits: { title: number; body: number; tags: number; tag: number; pages: number; links: number };
    export_folder: string;
    journal_title: string;
    today: string;
  };
};
