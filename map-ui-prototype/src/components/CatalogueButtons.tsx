// The buttons a skill, a tool, a subagent and a workflow share in the lists (architecture stage 367): its
// owner's, for the listing; anyone else's, for a report; and a moderator's, to take a listed one down.
import type { AgentConfig } from '../agentClient';
import { type OwnersLine, type ReviewQueue, askToList, askedNote, decide, report, withdraw } from '../catalogue';
import { ReasonButton } from './ReasonButton';

interface Item { cfg: AgentConfig; id: string; name: string }

/** `act` runs what a button does and shows what it came to. */
export function OwnerButtons({ cfg, id, name, line, busy, act }: Item & {
  line: OwnersLine; busy: boolean; act: (run: () => Promise<string>) => void;
}) {
  return (
    <>
      {line.ask && (
        <button type="button" className="demoback" disabled={busy} title={line.ask.title}
                onClick={() => act(async () => askedNote(name, await askToList(cfg, id)))}>{line.ask.label}</button>
      )}
      {line.back && (
        <button type="button" className="demoback" disabled={busy} title={line.back.title}
                onClick={() => act(async () => { await withdraw(cfg, id); return `${line.back!.done}: ${name}.`; })}>{line.back.label}</button>
      )}
    </>
  );
}

export function ReportButton({ cfg, id, name, reported, busy, onDone }: Item & {
  reported?: boolean; busy: boolean; onDone: (said: string) => void;
}) {
  return (
    <ReasonButton label={reported ? 'Reported' : 'Report'} disabled={busy}
                  title={reported ? 'You reported this. You can write another reason in place of your first'
                    : 'Tell the moderators what is wrong with it'}
                  ask={reported ? 'You reported this. A new reason replaces your first one.' : `Why are you reporting ${name}?`}
                  hint="It does not do what it says, it is unsafe, it copies someone else's work…" button="Send report"
                  onSend={async (why) => {
                    await report(cfg, id, why);
                    onDone(`Reported ${name} to the moderators. They see your reason, not your name.`);
                  }} />
  );
}

export function TakeDownButton({ cfg, id, name, busy, onDone }: Item & {
  busy: boolean; onDone: (said: string, queue: ReviewQueue) => void;
}) {
  return (
    <ReasonButton label="Take down…" danger disabled={busy} title="You are a moderator. Only its owner sees it then"
                  ask={`Why do you take ${name} down?`} hint="Its owner reads this. You can leave it empty." button="Take down" optional
                  onSend={async (why) => {
                    const queue = await decide(cfg, id, 'take_down', { reason: why });
                    onDone(`Took ${name} down. Only its owner sees it now.`, queue);
                  }} />
  );
}
