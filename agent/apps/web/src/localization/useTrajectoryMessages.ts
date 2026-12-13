import {usePlatformMessages} from './useLocalization'
import {TRAJECTORY_BASE,registerTrajectory} from './trajectory.mjs'
import {localizationHost} from './browser'
import {createTrajectoryPresentation} from './trajectory-presentation.mjs'
export function useTrajectoryMessages() {
 const t=usePlatformMessages('platform.trajectory',TRAJECTORY_BASE,registerTrajectory)
 return createTrajectoryPresentation(localizationHost.client,t)
}
