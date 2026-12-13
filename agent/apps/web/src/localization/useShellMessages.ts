import {usePlatformMessages} from './useLocalization';
import {SHELL_BASE,registerShell} from './shell.mjs';
export const useShellMessages=()=>usePlatformMessages('platform.shell',SHELL_BASE,registerShell);
