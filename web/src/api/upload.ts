import { api, type Upload } from "./client";

/**
 * init -> POST the file straight to S3 -> complete.
 * Processing then runs on the server; the UI polls the upload until it's ready.
 * `onProgress` gets 0-100 while the bytes go to S3.
 */
export async function uploadFile(
  file: File,
  workspaceId: number | undefined,
  onProgress?: (percent: number) => void,
): Promise<Upload> {
  // 1. ask our API for a presigned POST (creates the PENDING row)
  const { upload, presigned } = await api.initUpload(file, workspaceId);

  // 2. send the file directly to S3; our API never sees the bytes
  const form = new FormData();
  for (const [key, value] of Object.entries(presigned.fields)) form.append(key, value);
  form.append("file", file); // must be the LAST field: S3 ignores anything after it
  await postWithProgress(presigned.url, form, onProgress);

  // 3. tell the API we're done; it verifies with S3 and starts processing
  return api.completeUpload(upload.id);
}

/** fetch() can't report upload progress, so this one call uses XMLHttpRequest.
 * No authorization header here: S3 checks the presigned signature instead.
*/
function postWithProgress(
  url: string,
  form: FormData,
  onProgress?: (percent: number) => void,
): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress?.(Math.round((e.loaded / e.total) * 100));
    };
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300
        ? resolve()
        : reject(new Error(`Storage rejected the upload (${xhr.status})`));
    xhr.onerror = () => reject(new Error("Network error while uploading"));
    xhr.send(form);
  });
}
