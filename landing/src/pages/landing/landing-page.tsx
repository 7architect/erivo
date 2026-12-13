import { useLandingMotion } from "./use-landing-motion";
import { ArchitectureSection } from "./architecture-section";
import { ClosingSection } from "./closing-section";
import { EditionsSection } from "./editions-section";
import { FeaturesSection } from "./features-section";
import { HeroSection } from "./hero-section";
import { IntegrationsSection } from "./integrations-section";

import { QuickstartSection } from "./quickstart-section";
import { SiteFooter } from "./site-footer";
import { SiteHeader } from "./site-header";

export function LandingPage() {
  useLandingMotion();
  return (
    <>
      <SiteHeader />
      <main id="top">
        <HeroSection />
        <IntegrationsSection />
        <FeaturesSection />
        <ArchitectureSection />
        <QuickstartSection />
        <EditionsSection />

        <ClosingSection />
      </main>
      <SiteFooter />
    </>
  );
}
