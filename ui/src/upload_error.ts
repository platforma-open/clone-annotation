/**
 * Why an upload failed, for a message. The error names a missing file's path but not a
 * changed file, so the reason names neither. Any other error gets one general reason: its
 * raw text can be long and means little to the user.
 */
export function uploadErrorReason(message: string): string {
  if (message.includes("MTimeError")) return "a file changed after it was picked";
  if (message.includes("NoFileForUploading")) return "a file is no longer where it was picked from";
  return "a file could not be uploaded";
}
