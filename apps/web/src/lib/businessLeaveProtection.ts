export type BusinessLeaveParticipant = {
  id: string;
  label: string;
  isDirty: () => boolean;
  isSaving?: () => boolean;
  save: () => Promise<void>;
  discard?: () => void | Promise<void>;
};

export type BusinessLeaveFailureChoice = "retry" | "discard" | "stay";

export type BusinessLeaveFailureContext = {
  error: unknown;
  labels: string[];
};

export class BusinessLeaveStillDirtyError extends Error {
  readonly labels: string[];

  constructor(labels: string[]) {
    super(labels.length ? `${labels.join("、")}仍有修改尚未保存` : "仍有修改尚未保存");
    this.name = "BusinessLeaveStillDirtyError";
    this.labels = labels;
  }
}

export function participantsNeedingLeaveWork(
  participants: BusinessLeaveParticipant[],
): BusinessLeaveParticipant[] {
  const seenIds = new Set<string>();
  const output: BusinessLeaveParticipant[] = [];
  for (let index = participants.length - 1; index >= 0; index -= 1) {
    const participant = participants[index];
    if (!participant || seenIds.has(participant.id)) {
      continue;
    }
    seenIds.add(participant.id);
    if (participant.isDirty() || participant.isSaving?.() === true) {
      output.push(participant);
    }
  }
  return output;
}

export async function runBusinessLeaveAttempt({
  getParticipants,
  action,
  chooseAfterFailure,
}: {
  getParticipants: () => BusinessLeaveParticipant[];
  action: () => void | Promise<void>;
  chooseAfterFailure: (context: BusinessLeaveFailureContext) => Promise<BusinessLeaveFailureChoice>;
}): Promise<boolean> {
  while (true) {
    const participants = participantsNeedingLeaveWork(getParticipants());
    if (!participants.length) {
      await action();
      return true;
    }

    let saveError: unknown = null;
    try {
      for (const participant of participants) {
        await participant.save();
      }
      const unresolved = participantsNeedingLeaveWork(getParticipants());
      if (unresolved.length) {
        throw new BusinessLeaveStillDirtyError(uniqueLabels(unresolved));
      }
    } catch (caught) {
      saveError = caught;
    }

    if (saveError === null) {
      await action();
      return true;
    }

    const unresolved = participantsNeedingLeaveWork(getParticipants());
    const choice = await chooseAfterFailure({
      error: saveError,
      labels: saveError instanceof BusinessLeaveStillDirtyError
        ? saveError.labels
        : uniqueLabels(unresolved.length ? unresolved : participants),
    });
    if (choice === "retry") {
      continue;
    }
    if (choice === "discard") {
      const participantsToDiscard = participantsNeedingLeaveWork(getParticipants());
      for (const participant of participantsToDiscard) {
        await participant.discard?.();
      }
      await action();
      return true;
    }
    return false;
  }
}

function uniqueLabels(participants: BusinessLeaveParticipant[]): string[] {
  return Array.from(new Set(participants.map((participant) => participant.label.trim()).filter(Boolean)));
}
