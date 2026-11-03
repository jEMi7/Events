import { createFileRoute } from "@tanstack/react-router";
import { ArrowRight, CalendarCheck, PhoneCall, UsersRound } from "lucide-react";

import { Button } from "@/components/ui/button";
import { useAuthConfig } from "@/hooks/use-auth";
import "@/styles/welcome.css";

const REASONS: Record<string, string> = {
  signed_out: "You are signed out. Open the Events hub from the Communication Centre to continue.",
  expired:
    "That link has expired — links from the Communication Centre last one minute. Please click the button there again.",
  used: "That link has already been used. Please click the button in the Communication Centre again.",
  invalid: "That link is not valid. Please open the Events hub from the Communication Centre.",
  missing: "Please open the Events hub from the Communication Centre.",
  suspended: "Your access to the Events hub is switched off. Please speak to a director.",
  account_conflict:
    "Your Communication Centre account does not match your Events account. Please ask a director to check it.",
  not_configured:
    "The Events hub is not connected to the Communication Centre yet. Please contact IT.",
};

export const Route = createFileRoute("/signed-out")({
  validateSearch: (search: Record<string, unknown>) => ({
    reason: typeof search["reason"] === "string" ? search["reason"] : "signed_out",
  }),
  component: SignedOut,
});

function SignedOut() {
  const { reason } = Route.useSearch();
  const config = useAuthConfig();
  const signInUrl = config.data?.sign_in_url;

  return (
    <main className="welcome-page">
      <img
        className="welcome-campus"
        src="/images/login-campus-background.png"
        alt=""
        fetchPriority="high"
      />
      <div className="welcome-atmosphere" aria-hidden="true" />
      <header className="welcome-logo">
        <img
          src="/images/kent-business-college-logo-sidebar.png"
          alt="Kent Business College"
          width={438}
          height={201}
        />
      </header>
      <section className="welcome-copy" aria-labelledby="welcome-heading">
        <p className="welcome-eyebrow">Event Registrations Hub</p>
        <h1 id="welcome-heading">
          Event <span>calls</span>
        </h1>
        <p className="unified-home-intro">
          Confirm bookings before each event and collect feedback afterwards — part of the
          Engagement Centre.
        </p>
        <div className="unified-home-features">
          <div className="unified-home-feature">
            <span className="unified-home-feature-icon">
              <PhoneCall aria-hidden="true" />
            </span>
            <div>
              <h2>Your calling list</h2>
              <p>The events allocated to you, two days before they start.</p>
            </div>
          </div>
          <div className="unified-home-feature">
            <span className="unified-home-feature-icon">
              <UsersRound aria-hidden="true" />
            </span>
            <div>
              <h2>Every attendee</h2>
              <p>Confirmations, call backs and notes in one place.</p>
            </div>
          </div>
          <div className="unified-home-feature">
            <span className="unified-home-feature-icon">
              <CalendarCheck aria-hidden="true" />
            </span>
            <div>
              <h2>After the event</h2>
              <p>Attendance and optional feedback calls.</p>
            </div>
          </div>
        </div>
        <p className="welcome-slogan">
          A Brighter
          <br />
          Future Together
          <span aria-hidden="true" />
        </p>
      </section>
      <section className="welcome-login" aria-label="How to open the Events hub">
        <div className="unified-home-auth">
          <img
            className="welcome-card-logo"
            src="/images/kent-business-college-logo-sidebar.png"
            alt="Kent Business College"
            width={438}
            height={201}
          />
          <div className="welcome-card-heading">
            <h2>Open from the Communication Centre</h2>
            <p>{REASONS[reason] ?? REASONS["signed_out"]}</p>
          </div>
          <div className="welcome-auth-form">
            {signInUrl ? (
              <Button asChild className="w-full">
                <a href={signInUrl}>
                  Go to the Communication Centre{" "}
                  <ArrowRight aria-hidden="true" className="size-4" />
                </a>
              </Button>
            ) : null}
            <p className="mt-4 text-xs text-muted-foreground">
              There is no separate Events password. Agents use “Open event calls” on their Today
              page; directors use “Events dashboard” on the overview.
            </p>
          </div>
        </div>
      </section>
    </main>
  );
}
