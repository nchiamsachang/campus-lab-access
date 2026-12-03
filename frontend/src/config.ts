// fictional students and labs for the demo, never real people or bearcard numbers
export const STUDENTS = [
  { testId: "TEST-0001", name: "Avery Quinn" },
  { testId: "TEST-0002", name: "Jordan Reyes" },
] as const;

// the first lab is the default; the two fictional demo labs are set up by start.ps1, one always open and one closed today
export const LABS = ["lab-open-demo", "lab-101", "lab-202", "lab-closed-demo"] as const;

export const LAB_LABELS: Record<string, string> = {
  "lab-open-demo": "Demo lab — Open 24/7",
  "lab-closed-demo": "lab-closed-demo (outside-hours demo)",
};

// the vite dev server forwards /api to the local backend
export const API_BASE = "/api";
