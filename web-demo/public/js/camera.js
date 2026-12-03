// Helpers for the camera that have no browser dependency, so the Node tests run
// them.

// The time at which the camera captured a video frame, in milliseconds on the
// page's clock, from the metadata that requestVideoFrameCallback passes. Chrome
// reports captureTime for a camera's frames, as the specification recommends.
// Otherwise, presentationTime, when the browser submitted the frame for display,
// is the closest time that every browser reports.
export function frameTime(metadata) {
  return metadata.captureTime ?? metadata.presentationTime;
}
