// The "Hear sounds" switch (brain/orb_http.py /api/v1/hear_sounds): the same words on the phone and the desktop.
export type HearSounds = { on: boolean; sounds: [number, string][] };

/** Muted = I hear nothing at all, whatever this switch says. */
export const soundsLabel = (on: boolean, muted: boolean) => (!on ? "Sounds off" : muted ? "Sounds muted" : "Sounds on");
export const soundsHint = (on: boolean, muted: boolean) =>
  muted ? `Muted, so I hear nothing.${on ? " Unmuted, I also hear the sounds around you." : ""}`
    : on ? "I also hear the sounds around you, like a dog, a knock or an alarm." : "I only hear words, not the sounds around you.";
