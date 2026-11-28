// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025 ActiDoo GmbH

// What main.tsx loads for the UI5 components. Without the locale data a date picker asks
// a CDN for it and stays empty where there is no network.
import '@ui5/webcomponents-react/dist/Assets';
import '@/test/support/locators';
