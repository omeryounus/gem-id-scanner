import {
  PHOTO_CONSENT,
  PHOTO_CONSENT_KEY,
  clearPhotoConsent,
  getPhotoConsent,
  photoSharingAllowed,
  setPhotoConsent,
  subscribePhotoConsent,
} from "@/lib/photoConsent";

beforeEach(() => {
  window.localStorage.clear();
});

describe("photo consent store", () => {
  test("starts unanswered", () => {
    expect(getPhotoConsent()).toBeNull();
    expect(photoSharingAllowed()).toBe(false);
  });

  test("stores allow and deny in localStorage", () => {
    setPhotoConsent(PHOTO_CONSENT.ALLOW);
    expect(window.localStorage.getItem(PHOTO_CONSENT_KEY)).toBe("allow");
    expect(getPhotoConsent()).toBe("allow");
    expect(photoSharingAllowed()).toBe(true);

    setPhotoConsent(PHOTO_CONSENT.DENY);
    expect(getPhotoConsent()).toBe("deny");
    expect(photoSharingAllowed()).toBe(false);
  });

  test("rejects unknown values and ignores junk already in storage", () => {
    expect(() => setPhotoConsent("yes")).toThrow();
    expect(getPhotoConsent()).toBeNull();
    window.localStorage.setItem(PHOTO_CONSENT_KEY, "maybe");
    expect(getPhotoConsent()).toBeNull();
    expect(photoSharingAllowed()).toBe(false);
  });

  test("clear returns to unanswered", () => {
    setPhotoConsent(PHOTO_CONSENT.ALLOW);
    clearPhotoConsent();
    expect(getPhotoConsent()).toBeNull();
  });

  test("notifies subscribers on change, including from another tab, until unsubscribed", () => {
    const listener = jest.fn();
    const unsubscribe = subscribePhotoConsent(listener);

    setPhotoConsent(PHOTO_CONSENT.DENY);
    expect(listener).toHaveBeenCalledTimes(1);

    window.dispatchEvent(new StorageEvent("storage", { key: PHOTO_CONSENT_KEY }));
    expect(listener).toHaveBeenCalledTimes(2);

    window.dispatchEvent(new StorageEvent("storage", { key: "some-other-key" }));
    expect(listener).toHaveBeenCalledTimes(2);

    unsubscribe();
    setPhotoConsent(PHOTO_CONSENT.ALLOW);
    expect(listener).toHaveBeenCalledTimes(2);
  });
});
