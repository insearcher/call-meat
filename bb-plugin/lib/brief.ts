// The service takes up to 1500 characters, and nobody listens to more.
const most = 1200;

// Markdown reads badly aloud, and code says nothing on the phone.
const plain = (text: string) =>
  text
    .replace(/```[\s\S]*?(```|$)/g, " ")
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/^\s*(#{1,6}|>|[-*+])\s+/gm, "")
    .replace(/\*\*|__|`/g, "")
    .replace(/\s+/g, " ")
    .trim();

function shorten(text: string) {
  if (text.length <= most) return text;
  const start = text.slice(0, most);
  const sentence = start.search(/[.!?…][^.!?…]*$/);
  return sentence > most / 2
    ? start.slice(0, sentence + 1)
    : start.slice(0, start.lastIndexOf(" ")) + "…";
}

const heads = {
  done: "Finished.",
  failed: "Stopped with an error.",
  asks: "Waits for the owner's answer in BB.",
};
export type Reason = keyof typeof heads;

export function briefOf(reason: Reason, report: string | null) {
  const said = shorten(plain(report ?? ""));
  return said
    ? `${heads[reason]} The agent's last report: ${said}`
    : heads[reason];
}
