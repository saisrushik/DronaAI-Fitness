import { api } from "./api";

export type FindingFlag = "normal" | "high" | "low" | "abnormal" | "not_stated";

/** One measured value or observation in a medical document. */
export interface Finding {
  name: string;
  value: string;
  reference_range: string;
  flag: FindingFlag;
}

/** What the app worked out from a document. Any list can be empty. Not a diagnosis. */
export interface MedicalAnalysis {
  document_type: string;
  /** The date as written in the document, or "". */
  report_date: string;
  summary: string;
  findings: Finding[];
  /** Conditions the document itself states. */
  conditions: string[];
  medicines: string[];
  doctor_advice: string[];
  exercise_precautions: string[];
  diet_precautions: string[];
  /** Body areas the document says to protect, as the app's codes, such as "lower_back". */
  protect_areas: string[];
  /** Conditions the document states, as the codes the profile uses, such as "hypertension". */
  condition_codes: string[];
}

/** Where a document was uploaded: the profile page or a chat. */
export type DocumentSource = "profile" | "chat";

/** One entry of a customer's medical history. Only the analysis is stored, not the file. */
export interface MedicalDocument {
  id: string;
  file_name: string;
  file_type: "pdf" | "png" | "jpg";
  size_bytes: number;
  pages: number | null;
  source: DocumentSource;
  created_at: string;
  analysis: MedicalAnalysis;
}

/** For the `accept` attribute of the file picker. */
export const DOCUMENT_FILE_TYPES = ".pdf,.png,.jpg,.jpeg";

const MAX_FILE_MB = 10;

const CONTENT_TYPES: Record<string, string> = {
  pdf: "application/pdf",
  png: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
};

/** The content type to upload a file with, or null when it is not a PDF, PNG or JPG. */
function contentTypeOf(file: File): string | null {
  if (Object.values(CONTENT_TYPES).includes(file.type)) return file.type;
  // Some systems do not report a type, so fall back to the end of the file's name.
  const extension = file.name.split(".").pop()?.toLowerCase() ?? "";
  return CONTENT_TYPES[extension] ?? null;
}

/**
 * Why a file cannot be uploaded, or "" when it can. The server checks the same things;
 * checking here first saves sending a file that is sure to be refused.
 */
export function fileProblem(file: File): string {
  if (!contentTypeOf(file)) return "Only PDF, PNG and JPG files can be uploaded.";
  if (file.size > MAX_FILE_MB * 1024 * 1024) return `The file is larger than ${MAX_FILE_MB} MB.`;
  return "";
}

// The longest file name the server accepts. It keeps its own short, clean copy of the name.
const MAX_NAME_CHARS = 200;

export const medicalApi = {
  list: () => api.get<MedicalDocument[]>("/medical-documents"),
  /** Sends the file to be read and analysed. This can take up to a minute. */
  upload: (file: File, source: DocumentSource) => {
    const query = new URLSearchParams({ name: file.name.slice(0, MAX_NAME_CHARS), source });
    const contentType = contentTypeOf(file) ?? "application/octet-stream";
    return api.upload<MedicalDocument>(`/medical-documents?${query}`, file, contentType);
  },
  remove: (id: string) => api.delete<{ message: string }>(`/medical-documents/${id}`),
};
