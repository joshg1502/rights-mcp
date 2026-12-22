import React from "react";
import { Composition } from "remotion";
import { Demo, DEMO_DURATION } from "./Demo";
import { Icon } from "./Icon";

export const RemotionRoot: React.FC = () => (
  <>
  <Composition
    id="Demo"
    component={Demo}
    durationInFrames={DEMO_DURATION}
    fps={30}
    width={800}
    height={800}
  />
  <Composition id="Icon" component={Icon} durationInFrames={1} fps={30} width={512} height={512} />
  </>
);
