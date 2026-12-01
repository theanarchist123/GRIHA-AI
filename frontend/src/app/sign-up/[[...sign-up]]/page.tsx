"use client";

import { SignUp, useAuth, useUser } from "@clerk/nextjs";
import { useRouter } from "next/navigation";
import { useEffect } from "react";

export default function Page() {
  const { isLoaded, isSignedIn } = useAuth();
  const { user } = useUser();
  const router = useRouter();

  useEffect(() => {
    if (isLoaded && isSignedIn) {
      const completed = Boolean(user?.unsafeMetadata?.onboardingCompleted);
      router.replace(completed ? "/dashboard" : "/onboarding");
    }
  }, [isLoaded, isSignedIn, user, router]);

  if (!isLoaded || isSignedIn) {
    return <div className="min-h-screen bg-cream" />;
  }

  return (
    <div className="min-h-screen flex items-center justify-center bg-cream">
      <SignUp
        path="/sign-up"
        routing="path"
        signInUrl="/sign-in"
        forceRedirectUrl="/onboarding"
        fallbackRedirectUrl="/onboarding"
      />
    </div>
  );
}