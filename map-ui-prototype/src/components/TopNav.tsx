import { AccountBadge } from './AccountBadge';
import { IGuideMark } from './IGuideMark';
import { TopNavPlatform } from './TopNav.platform';
import { isPlatformVariant } from '../uiVariant';
import type { AgentConfig, WhoAmI } from '../agentClient';

export interface TopNavProps {
  /** Server-side DEMO_MODE: the deployment needs no key, so there is nothing to configure. */
  demoMode?: boolean;
  /** Who the server says we are, in TOKEN mode only — null in dev and demo, which identify
   *  nobody, and null until the answer lands. */
  me?: WhoAmI | null;
  /** For the account card, where someone without access asks for it (stage 365). */
  cfg: AgentConfig;
  onLookAgain: () => void;
  onToggleSettings: () => void;
  /** Whether the left panel is shown, and the toggle at the left of the bar (stage 146). */
  panelOpen: boolean;
  onTogglePanel: () => void;
  /** The platform header's History button and its count. That header is kept as it was, so its
   *  button now opens the left panel on Chats. */
  onToggleHistory: () => void;
  sessionCount: number;
}

// The header for the rs-embed deployment (issue #20). This used to mirror the I-GUIDE platform
// chrome with non-functional placeholders — Collections / Apps / Support / a search box — which
// made the page look like the platform without behaving like it: every one of them was dead on
// click. They are gone, and the one link that DOES go somewhere replaces them.
//
// The MARK is the link back to the platform, so there is no separate text link. Only the settings
// gear remains on the right: the jpy badge and the account avatar were platform placeholders that
// did nothing here.
//
// Since stage 146 the bar holds no tabs and no History button: Chats, Tools and Workflows are
// sections of the left panel. The panel's toggle is at the left of the bar, before the mark, in
// both states (stage 150). Stage 148 moved it beside the section tabs while the panel was shown;
// in use that read as a button that jumps between two places, and the maintainer asked for it
// back.
//
// The bar is flush (stage 150): full width, on the left panel's surface, a hairline under it, so
// the bar, the left panel and the chat column read as one frame around the pane. It was a floating
// rounded card, which the design draft never drew. `.flush` is this header's only: the platform
// build's header (TopNav.platform.tsx) keeps the card.
/** The left panel's toggle, at the left of the top bar (stages 146 and 150). The lens when the
 *  panel is shown; the icon and the name stay the same in both states, and aria-pressed is the
 *  state. */
export function PanelToggle({ open, onToggle }: { open: boolean; onToggle: () => void }) {
  return (
    <button type="button" className="circle paneltoggle" aria-pressed={open}
            aria-controls="sidepanel" aria-label="Side panel"
            title={open ? 'Hide the side panel: chats, tools and workflows'
                        : 'Show the side panel: chats, tools and workflows'}
            onClick={onToggle}>
      <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8"
           strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <rect x="3.5" y="4.5" width="17" height="15" rx="2.5" />
        <path d="M9.5 4.5v15" />
      </svg>
    </button>
  );
}

function TopNavRsEmbed(p: TopNavProps) {
  return (
    <header className="bar flush">
      <div className="bar-inner">
        <PanelToggle open={p.panelOpen} onToggle={p.onTogglePanel} />
        <div className="brand">
          <a className="marklink" href="https://platform.i-guide.io" target="_blank"
             rel="noopener noreferrer" aria-label="Back to the I-GUIDE Platform"
             title="Back to the I-GUIDE Platform">
            <IGuideMark className="iglogo" />
          </a>
          <span className="brand-name">I-GUIDE AI</span>
        </div>
        <div className="grow" />
        <AccountBadge me={p.me ?? null} cfg={p.cfg} onLookAgain={p.onLookAgain} />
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
