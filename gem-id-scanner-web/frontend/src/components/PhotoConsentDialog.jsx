import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { PHOTO_CONSENT } from "@/lib/photoConsent";

/**
 * Asked once, before the first photo could go to Google Gemini. Closing it
 * with Escape cancels the scan and stores nothing, so it is asked again.
 */
export function PhotoConsentDialog({ open, onChoose, onCancel }) {
  return (
    <AlertDialog open={open} onOpenChange={(next) => !next && onCancel()}>
      <AlertDialogContent data-testid="photo-consent-dialog">
        <AlertDialogHeader>
          <AlertDialogTitle>Send specimen photos to Google Gemini?</AlertDialogTitle>
          <AlertDialogDescription>
            To identify a stone from its photo, Field Bench sends the photo to Google Gemini through Firebase AI Logic, a Google service. The photo is
            re-encoded in this browser first, so location and camera details are removed.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <p className="text-sm text-muted-foreground">
          If you keep photos on this computer, Gemini never receives them. It ranks only the measured colours, with Gemini Nano on this computer when Chrome
          has it, otherwise as text in Google&apos;s cloud. Those results are less certain.
        </p>
        <p className="text-sm text-muted-foreground">You can change this at any time on the Privacy page.</p>
        <AlertDialogFooter>
          <AlertDialogCancel onClick={() => onChoose(PHOTO_CONSENT.DENY)} data-testid="photo-consent-deny">
            Keep photos on this computer
          </AlertDialogCancel>
          <AlertDialogAction onClick={() => onChoose(PHOTO_CONSENT.ALLOW)} data-testid="photo-consent-allow">
            Allow
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
