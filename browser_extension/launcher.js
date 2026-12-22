'use strict';

chrome.action.onClicked.addListener(() => {
  void chrome.tabs.create({url: 'http://127.0.0.1:8511/'});
});
