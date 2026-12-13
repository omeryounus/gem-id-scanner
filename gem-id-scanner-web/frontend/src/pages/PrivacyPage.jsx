import { PageHeader, Panel, Eyebrow } from "@/components/Bits";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { firebaseConfigured } from "@/lib/firebaseApp";
import { PHOTO_CONSENT, clearPhotoConsent, setPhotoConsent, usePhotoConsent } from "@/lib/photoConsent";

const SECTIONS = [
  ["No account, no tracking", "Field Bench on the web has no sign-up and no paywall. Your browser gets a random anonymous ID so we can keep your gallery and records together and enforce the same limits as the phone: 5 scans per day and 20 saved specimens. We run no ads and no third-party analytics."],
  ["What leaves your device", "Before the first scan, Field Bench asks whether specimen photos may go to Google Gemini through Firebase AI Logic. If you allow it, each scan sends the photo to cloud Gemini once. If you keep photos on this computer, Gemini never receives them: it ranks only the measured colours, with Gemini Nano on this computer when Chrome has it, otherwise as text in Google's cloud. Every photo is re-encoded in the browser before any upload, so location and camera details (EXIF) never leave it. Each analysis names the route: on-device, cloud text, cloud vision, or colour shortlist."],
  ["API keys stay out of the page", "The browser talks to Firebase AI Logic. It does not embed a Gemini API key. App Check guards the cloud call. Remote Config can change the cloud model name without a new build."],
  ["What we store", "Cloud-vision photos, the analysis result, and the records you save — tied only to your anonymous browser ID. Scans whose photo did not go to Gemini keep the JPEG in this browser. Catalog browsing stores nothing."],
  ["Phones", "Saves made only on an iPhone stay on that iPhone until the iOS app posts them. Photos posted by the iOS or Android apps carry a source badge in your gallery."],
  ["Deleting data", "Delete records at any time from Records. Clearing this site's browser storage disconnects you from your anonymous ID; the data then becomes unreachable and is purged on our retention cycle."],
];

function PhotoConsentSetting() {
  const consent = usePhotoConsent();
  const allowed = consent === PHOTO_CONSENT.ALLOW;
  const status = allowed
    ? "Allowed. Each scan sends the re-encoded photo to Google Gemini once."
    : consent === PHOTO_CONSENT.DENY
      ? "Off. Photos stay on this computer; Gemini ranks the measured colours only."
      : "Not chosen yet. Your next scan will ask. Until then, no photo is sent to Gemini.";
  return (
    <Panel className="mb-3 p-6" data-testid="privacy-photo-consent">
      <div className="flex items-start justify-between gap-4">
        <div>
          <label htmlFor="photo-consent-switch" className="font-display text-base font-medium md:text-lg">
            Send specimen photos to Google Gemini
          </label>
          <p className="mt-1.5 text-sm leading-relaxed text-muted-foreground" data-testid="privacy-photo-consent-status">
            {status} Stored only in this browser.
          </p>
        </div>
        <Switch
          id="photo-consent-switch"
          checked={allowed}
          onCheckedChange={(on) => setPhotoConsent(on ? PHOTO_CONSENT.ALLOW : PHOTO_CONSENT.DENY)}
          data-testid="privacy-photo-consent-switch"
        />
      </div>
      {consent && (
        <Button variant="link" size="sm" className="mt-2 h-auto px-0" onClick={clearPhotoConsent} data-testid="privacy-photo-consent-reset">
          Ask me again on the next scan
        </Button>
      )}
    </Panel>
  );
}

export default function PrivacyPage() {
  return (
    <div className="rise max-w-3xl">
      <PageHeader eyebrow="Station 06 · Privacy" title="How your data moves" testid="privacy-header" />
      {firebaseConfigured && <PhotoConsentSetting />}
      <div className="space-y-3" data-testid="privacy-content">
        {SECTIONS.map(([t, body], i) => (
          <Panel key={t} className="grid gap-2 p-6 sm:grid-cols-[48px_1fr]">
            <span className="font-mono text-sm text-primary">0{i + 1}</span>
            <div>
              <h2 className="font-display text-base font-medium md:text-lg">{t}</h2>
              <p className="mt-1.5 text-sm leading-relaxed text-muted-foreground">{body}</p>
            </div>
          </Panel>
        ))}
      </div>
      <Eyebrow className="mt-8">Last updated · December 2026</Eyebrow>
    </div>
  );
}
