import { appVersion } from "@/lib/version";
import {
  BusinessLeaveProtectionProvider,
  BusinessNoticeProvider,
  RuntimeStorageProvider,
} from "@/components/page";
import { BusinessWorkflowWorkspace } from "./BusinessWorkflowWorkspace";
import { LoginGate } from "./LoginGate";

export default function HomePage() {
  return (
    <LoginGate>
      <BusinessNoticeProvider>
        <BusinessLeaveProtectionProvider>
          <RuntimeStorageProvider>
            <BusinessWorkflowWorkspace appVersion={appVersion} />
          </RuntimeStorageProvider>
        </BusinessLeaveProtectionProvider>
      </BusinessNoticeProvider>
    </LoginGate>
  );
}
