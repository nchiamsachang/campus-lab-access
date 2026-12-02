// fictional students and labs for the demo, never real people or bearcard numbers
export const STUDENTS = [
  { testId: "TEST-0001", name: "Avery Quinn" },
  { testId: "TEST-0002", name: "Jordan Reyes" },
] as const;

export const LABS = ["lab-101", "lab-202"] as const;

// the vite dev server forwards /api to the local backend
export const API_BASE = "/api";
