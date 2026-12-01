import { AccountBadge } from './AccountBadge';
import { IGuideMark } from './IGuideMark';
import { SegmentedControl } from './SegmentedControl';
import { TopNavPlatform } from './TopNav.platform';
import { isPlatformVariant, type AppTab } from '../uiVariant';
import type { WhoAmI } from '../agentClient';

export interface TopNavProps {
  /** Server-side DEMO_MODE: the deployment needs no key, so there is nothing to configure. */
  demoMode?: boolean;
  /** Who the server says we are, in TOKEN mode only — null in dev and demo, which identify
   *  nobody, and null until the answer lands. */
  me?: WhoAmI | null;
  onToggleSettings: () => void;
  onToggleHistory: () => void;
  sessionCount: number;
  tab: AppTab;
  /** The tabs beside Chat, from the page's plugins, in order. */
  tabs?: { id: AppTab; label: string; title: string }[];
  onSetTab: (t: AppTab) => void;
}

// Chat is the shell's own tab. The others are plugins' (the `tabs` slot, stage 136).
const CHAT_TAB = { id: 'chat', label: 'Chat', title: 'Ask anything — the map opens when an answer needs it' };

// The header for the rs-embed deployment (issue #20). This used to mirror the I-GUIDE platform
// chrome with non-functional placeholders — Collections / Apps / Support / a search box — which
// made the page look like the platform without behaving like it: every one of them was dead on
// click. They are gone, and the one link that DOES go somewhere replaces them.
//
// The MARK is the link back to the platform, so there is no separate text link. Only History
// and the settings gear remain on the right: the jpy badge and the account avatar were platform
// placeholders that did nothing here.
function TopNavRsEmbed(p: TopNavProps) {
  return (
    <header className="bar">
      <div className="bar-inner">
        <div className="brand">
          <a className="marklink" href="https://platform.i-guide.io" target="_blank"
             rel="noopener noreferrer" aria-label="Back to the I-GUIDE Platform"
             title="Back to the I-GUIDE Platform">
            <IGuideMark className="iglogo" />
          </a>
          <span className="brand-name">I-GUIDE AI</span>
        </div>
        {/* A demo surface, not a second app: the tabs choose what the page is SET UP for, and
            the conversation carries across all of them. The shared control (stage 145). */}
        <SegmentedControl className="topnav-seg" label="Workspace" value={p.tab} onChange={p.onSetTab}
          items={[CHAT_TAB, ...(p.tabs || [])]} />
        <div className="grow" />
        <button className="navbtn" title="Past conversations" onClick={p.onToggleHistory}>
          History{p.sessionCount ? ` (${p.sessionCount})` : ''}
        </button>
        <AccountBadge me={p.me ?? null} />
        {/* In demo mode there is no key to enter and no endpoint worth changing, and the one
            control the dialog still offered — the mock/live switch — is not what an audience
            should find first. Hidden rather than disabled: a greyed gear invites a click that
            explains nothing. */}
        {!p.demoMode && (
          <button className="navbtn gear" title="Connection settings" onClick={p.onToggleSettings}>⚙</button>
        )}
      </div>
    </header>
  );
}

// The original prototype page is kept verbatim in TopNav.platform.tsx and selected here, so
// switching back is a build flag rather than a revert. See src/uiVariant.ts.
export function TopNav(p: TopNavProps) {
  return isPlatformVariant ? <TopNavPlatform {...p} /> : <TopNavRsEmbed {...p} />;
}
